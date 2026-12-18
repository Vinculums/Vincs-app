from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence

from agent_framework import (AgentSession, ChatContext, ChatMiddleware, ChatMiddlewareLayer,
                             ContextProvider, FunctionInvocationContext, FunctionMiddleware,
                             FunctionTool, SessionContext, tool)
from vinc_client import (AsyncVincClient, VincNotFound, VincQuotaExceeded, VincUnavailable,
                         format_brief, format_search)
from vinc_client.compiler import ContextPolicy, arole_prefetch
from vinc_client.context import DEFAULT_MAX_CHARS
from vinc_client.package import DEFAULT_PACKAGE_MAX_CHARS, package_space
from vinc_client.prefetch import DEFAULT_PREFETCH_MAX_CHARS
from vinc_client.tool_policy import RoleToolPolicy
from vinc_client.doc_tool import aread_document, doc_tool_allowed
from vinc_client.tools import (BRIEF_DESCRIPTION, BRIEF_NAME, DOC_DESCRIPTION, DOC_NAME,
                               SEARCH_DESCRIPTION, SEARCH_LIMIT_DEFAULT, SEARCH_NAME,
                               TOOL_CALLS_PER_RUN, BriefArgs, DocArgs, SearchArgs, ToolCallCap,
                               temporal_options)
from vinc_client.tools import (DOC_PUT_DESCRIPTION, DOC_PUT_NAME, INGEST_DESCRIPTION, INGEST_NAME,
                               DocPutArgs, IngestArgs)
from vinc_client.write_tools import arun_doc_put, arun_ingest

DEFAULT_SOURCE_ID = "vinc"
log = logging.getLogger("vinc_agent_framework")
NO_CHAT_MIDDLEWARE = ("Role %s disallows tools, but this chat client runs no chat middleware "
                      "(it does not include ChatMiddlewareLayer), so the model still sees them; "
                      "calls to them are refused.")


def _last_user_text(messages: Sequence[Any]) -> str:
    for message in reversed(list(messages or [])):
        if str(getattr(message, "role", "")).lower().endswith("user"):
            return (getattr(message, "text", "") or "").strip()
    return ""


def create_vinc_tools(client: AsyncVincClient, *, max_chars: int = DEFAULT_MAX_CHARS,
                      cap: ToolCallCap | None = None,
                      documents: bool = False, writes: bool = False) -> list[FunctionTool]:
    client = client.without_retries()

    @tool(name=BRIEF_NAME, description=BRIEF_DESCRIPTION, schema=BriefArgs)
    async def vinc_brief(query: str, mode: str | None = None, historical: bool | None = None,
                         as_of: str | None = None, known_at: str | None = None) -> str:
        if cap is not None and not cap.spend():
            return cap.message
        try:
            return (format_brief(await client.brief(query, **temporal_options(mode, historical, as_of, known_at)), max_chars=max_chars)
                    or "Vinc has no single node for that; try vinc_search.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return f"Vinc is not available right now ({exc.code}); answer without it."
        except VincNotFound as exc:
            if exc.code != "not_found":
                raise
            return f"Vinc found nothing for that ({exc.code}); try a different query."

    @tool(name=SEARCH_NAME, description=SEARCH_DESCRIPTION, schema=SearchArgs)
    async def vinc_search(query: str, limit: int = SEARCH_LIMIT_DEFAULT, mode: str | None = None,
                          historical: bool | None = None, as_of: str | None = None,
                          known_at: str | None = None) -> str:
        if cap is not None and not cap.spend():
            return cap.message
        try:
            return (format_search(await client.search(query, limit=limit, **temporal_options(mode, historical, as_of, known_at)), max_chars=max_chars,
                                  limit=limit)
                    or "No matches in Vinc.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return f"Vinc is not available right now ({exc.code}); answer without it."

    @tool(name=DOC_NAME, description=DOC_DESCRIPTION, schema=DocArgs)
    async def vinc_doc_get(doc_id: str, start: int | None = None, end: int | None = None,
                           section: str | None = None) -> str:
        if cap is not None and not cap.spend():
            return cap.message
        return await aread_document(client, doc_id, start=start, end=end, section=section)

    tools = [vinc_brief, vinc_search, vinc_doc_get] if documents else [vinc_brief, vinc_search]
    if not writes:
        return tools

    @tool(name=INGEST_NAME, description=INGEST_DESCRIPTION, schema=IngestArgs)
    async def vinc_ingest(nodes: list[dict[str, Any]],
                          edges: list[dict[str, Any]] | None = None) -> str:
        return await arun_ingest(client, nodes, edges)

    @tool(name=DOC_PUT_NAME, description=DOC_PUT_DESCRIPTION, schema=DocPutArgs)
    async def vinc_doc_put(text: str, doc_id: str | None = None, title: str | None = None,
                           valid_from: str | None = None,
                           expected_content_hash: str | None = None) -> str:
        return await arun_doc_put(client, text, doc_id, title, valid_from, expected_content_hash)

    return tools + [vinc_ingest, vinc_doc_put]


class _HideDisallowedTools(ChatMiddleware):

    def __init__(self, policy: RoleToolPolicy) -> None:
        self.policy = policy
        self._warned = False

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        options = dict(context.options or {})
        tools = list(options.get("tools") or [])
        if not self._warned:
            self._warned = True
            self.policy.warn_unmatched(tools)
        allowed = self.policy.allowed(tools)
        if len(allowed) != len(tools):
            if allowed:
                options["tools"] = allowed
            else:
                options.pop("tools", None)
                options.pop("tool_choice", None)
            context.options = options
        await call_next()


class _RefuseDisallowedTools(FunctionMiddleware):

    def __init__(self, policy: RoleToolPolicy) -> None:
        self.policy = policy
        self.used = 0

    async def process(self, context: FunctionInvocationContext,
                      call_next: Callable[[], Awaitable[None]]) -> None:
        name = context.function.name
        position, self.used = self.used, self.used + 1
        if self.policy.over_budget(position):
            context.result = self.policy.budget_message()
            return
        if self.policy.allows(name):
            await call_next()
            return
        context.result = self.policy.refusal(name)


class VincContextProvider(ContextProvider):

    def __init__(self, client: AsyncVincClient | None = None, *, api_key: str | None = None,
                 base_url: str | None = None, space: str | None = None,
                 source_id: str = DEFAULT_SOURCE_ID, search_fallback: bool = True,
                 max_chars: int = DEFAULT_MAX_CHARS, max_excerpts: int = 3,
                 min_query_chars: int = 3, expose_tools: bool = False,
                 prefetch_role: str | None = None,
                 prefetch_max_chars: int = DEFAULT_PREFETCH_MAX_CHARS,
                 tool_calls_per_run: int | None = TOOL_CALLS_PER_RUN,
                 prefetch_pin: str | None = None,
                 capability_map: Mapping[str, str] | None = None,
                 context_policy: ContextPolicy | None = None,
                 expose_documents: bool = False, expose_writes: bool = False) -> None:
        if prefetch_pin is not None and not prefetch_role:
            raise ValueError("prefetch_pin needs prefetch_role")
        if context_policy is not None and not prefetch_role:
            raise ValueError("context_policy needs prefetch_role")
        if expose_documents and not expose_tools:
            raise ValueError("expose_documents needs expose_tools")
        if expose_writes and not expose_tools:
            raise ValueError("expose_writes needs expose_tools")
        self.context_policy = context_policy
        self.expose_documents = expose_documents
        self.expose_writes = expose_writes
        super().__init__(source_id)
        self.client = client or AsyncVincClient(api_key, base_url=base_url, space=space)
        self._owns_client = client is None
        self.search_fallback = search_fallback
        self.max_chars = max_chars
        self.max_excerpts = max_excerpts
        self.min_query_chars = min_query_chars
        self.prefetch_role = prefetch_role
        self.prefetch_max_chars = prefetch_max_chars
        self.prefetch_pin = prefetch_pin
        self.expose_tools = expose_tools
        self.tool_calls_per_run = tool_calls_per_run
        self.capability_map = capability_map

    def _read_tool(self) -> Any:
        if not self.expose_documents:
            return False
        return lambda contract: doc_tool_allowed(contract, self.capability_map)

    async def before_run(self, *, agent: Any, session: AgentSession, context: SessionContext,
                         state: dict[str, Any]) -> None:
        task = _last_user_text(context.input_messages)
        if self.prefetch_role:
            if self.context_policy is not None or self.expose_documents:
                fetched = await arole_prefetch(self.client, self.prefetch_role, task,
                                               policy=self.context_policy,
                                               max_chars=self.prefetch_max_chars,
                                               pin=self.prefetch_pin,
                                               read_tool=self._read_tool())
            else:
                fetched = await self.client.prefetch_with_contract(
                    self.prefetch_role, task, max_chars=self.prefetch_max_chars,
                    pin=self.prefetch_pin)
            block = fetched.block
            policy = RoleToolPolicy.from_contract(fetched.contract, self.capability_map)
            if policy:
                if policy.disallowed and not isinstance(getattr(agent, "client", None),
                                                        ChatMiddlewareLayer):
                    log.warning(NO_CHAT_MIDDLEWARE, policy.role_id)
                context.extend_middleware(self.source_id, [_HideDisallowedTools(policy),
                                                           _RefuseDisallowedTools(policy)])
        else:
            block = await self.client.get_context(
                task, search_fallback=self.search_fallback,
                max_chars=self.max_chars, max_excerpts=self.max_excerpts,
                min_query_chars=self.min_query_chars)
        if block:
            context.extend_instructions(self.source_id, block)
        if self.expose_tools:
            context.extend_tools(self.source_id, create_vinc_tools(
                self.client, max_chars=self.max_chars, cap=ToolCallCap(self.tool_calls_per_run),
                documents=self.expose_documents, writes=self.expose_writes))

    async def after_run(self, *, agent: Any, session: AgentSession, context: SessionContext,
                        state: dict[str, Any]) -> None:
        return None

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()


async def record_episode(client: AsyncVincClient, title: str, **fields: Any) -> dict[str, Any]:
    return await client.record_episode(title, **fields)


async def record_run(client: AsyncVincClient, run_id: str, *, role: str, outcome: str,
                     **fields: Any) -> dict[str, Any]:
    return await client.record_run(run_id, role=role, outcome=outcome, **fields)


class PackageProvider(ContextProvider):

    def __init__(self, client: AsyncVincClient, package_id: str, *, space: str,
                 source_id: str = "vinc-package",
                 max_chars: int = DEFAULT_PACKAGE_MAX_CHARS) -> None:
        super().__init__(source_id)
        self.client = client
        self.package_id = package_id
        self.space = package_space(space)
        self.max_chars = max_chars

    async def before_run(self, *, agent: Any, session: AgentSession, context: SessionContext,
                         state: dict[str, Any]) -> None:
        block = await self.client.get_package_context(self.package_id, space=self.space,
                                                      max_chars=self.max_chars)
        context.extend_instructions(self.source_id, block)

    async def after_run(self, *, agent: Any, session: AgentSession, context: SessionContext,
                        state: dict[str, Any]) -> None:
        return None


async def write_package(client: AsyncVincClient, question: str, conclusion: str, *,
                        claims: Iterable[dict[str, Any]], produced_by: str, run_id: str,
                        space: str, **fields: Any) -> dict[str, Any]:
    return await client.write_package(question, conclusion, claims=claims, produced_by=produced_by,
                                      run_id=run_id, space=space, **fields)


async def prefetch(client: AsyncVincClient, role_id: str, task: str, **fields: Any) -> str:
    return await client.prefetch(role_id, task, **fields)
