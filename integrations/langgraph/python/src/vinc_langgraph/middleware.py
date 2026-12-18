from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, Mapping

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import ToolMessage
from vinc_client import AsyncVincClient, VincClient
from vinc_client.compiler import ContextPolicy, arole_prefetch, role_prefetch
from vinc_client.doc_tool import doc_tool_allowed
from vinc_client.context import DEFAULT_MAX_CHARS
from vinc_client.package import DEFAULT_PACKAGE_MAX_CHARS, package_space
from vinc_client.prefetch import DEFAULT_PREFETCH_MAX_CHARS
from vinc_client.tool_policy import RoleToolPolicy, tool_name
from vinc_client.tools import DOC_NAME, TOOL_CALLS_PER_RUN, VINC_TOOL_NAMES, cap_message

from .helpers import build_system_message, last_user_text


def run_tool_call_ids(messages: Any, names: Any = None) -> list[str]:
    ids: list[str] = []
    for message in messages or ():
        kind = getattr(message, "type", "")
        if kind == "human":
            ids = []
        elif kind == "ai":
            ids.extend(call["id"] for call in (getattr(message, "tool_calls", None) or [])
                       if (names is None or call.get("name") in names) and call.get("id"))
    return ids


def vinc_tool_call_ids(messages: Any) -> list[str]:
    return run_tool_call_ids(messages, VINC_TOOL_NAMES)


def _run_marker(messages: Any) -> tuple[str, str]:
    for message in reversed(list(messages or ())):
        if getattr(message, "type", "") == "human":
            message_id = getattr(message, "id", None)
            if message_id:
                return ("id", str(message_id))
            break
    return ("text", last_user_text(messages))


def _has_doc_tool(tools: Any) -> bool:
    return any(tool_name(tool) == DOC_NAME for tool in tools or ())


_CACHE_ENTRIES = 64


class VincContextMiddleware(AgentMiddleware):

    def __init__(self, client: VincClient | None = None,
                 async_client: AsyncVincClient | None = None, *, api_key: str | None = None,
                 base_url: str | None = None, space: str | None = None,
                 search_fallback: bool = True, max_chars: int = DEFAULT_MAX_CHARS,
                 max_excerpts: int = 3, cache_seconds: float = 60.0,
                 prefetch_role: str | None = None,
                 prefetch_max_chars: int = DEFAULT_PREFETCH_MAX_CHARS,
                 tool_calls_per_run: int | None = TOOL_CALLS_PER_RUN,
                 prefetch_pin: str | None = None,
                 capability_map: Mapping[str, str] | None = None,
                 context_policy: ContextPolicy | None = None) -> None:
        super().__init__()
        if prefetch_pin is not None and not prefetch_role:
            raise ValueError("prefetch_pin needs prefetch_role")
        if context_policy is not None and not prefetch_role:
            raise ValueError("context_policy needs prefetch_role")
        self.context_policy = context_policy
        self._config = {"api_key": api_key, "base_url": base_url, "space": space}
        self._client = client
        self._async_client = async_client
        self.search_fallback = search_fallback
        self.max_chars = max_chars
        self.max_excerpts = max_excerpts
        self.cache_seconds = cache_seconds
        self.prefetch_role = prefetch_role
        self.prefetch_max_chars = prefetch_max_chars
        self.prefetch_pin = prefetch_pin
        self.tool_calls_per_run = tool_calls_per_run
        self.capability_map = capability_map
        self._cache: dict[tuple, tuple[float, str | None]] = {}
        self._prefetched: dict[tuple, tuple[str, RoleToolPolicy]] = {}
        self._cache_generation = 0

    def _capped(self, request: Any) -> ToolMessage | None:
        limit, call = self.tool_calls_per_run, request.tool_call
        if limit is None or call.get("name") not in VINC_TOOL_NAMES or not call.get("id"):
            return None
        messages = (getattr(request, "state", None) or {}).get("messages")
        if call["id"] in vinc_tool_call_ids(messages)[limit:]:
            return ToolMessage(content=cap_message(limit), name=call["name"],
                               tool_call_id=call["id"])
        return None

    @staticmethod
    def _refusal(request: Any, policy: RoleToolPolicy, messages: Any) -> ToolMessage | None:
        call = request.tool_call
        name = call.get("name")
        if policy.tool_calls is not None and call.get("id"):
            ids = run_tool_call_ids(messages)
            if call["id"] in ids and policy.over_budget(ids.index(call["id"])):
                return ToolMessage(content=policy.budget_message(), name=name,
                                   tool_call_id=call["id"])
        if policy.allows(name):
            return None
        return ToolMessage(content=policy.refusal(name), name=name,
                           tool_call_id=call.get("id") or "")

    def _refused(self, request: Any) -> ToolMessage | None:
        if not self.prefetch_role:
            return None
        messages = (getattr(request, "state", None) or {}).get("messages")
        policy = self._kept_policy(self.client, messages)
        if policy is None and self.context_policy is not None:
            policy = RoleToolPolicy.from_contract(self.client.without_retries().role(
                self.prefetch_role, pin=self.prefetch_pin), self.capability_map)
        if policy is None:
            policy = self._prefetch(messages)[1]
        return self._refusal(request, policy, messages)

    async def _arefused(self, request: Any) -> ToolMessage | None:
        if not self.prefetch_role:
            return None
        messages = (getattr(request, "state", None) or {}).get("messages")
        policy = self._kept_policy(self.async_client, messages)
        if policy is None and self.context_policy is not None:
            policy = RoleToolPolicy.from_contract(await self.async_client.without_retries().role(
                self.prefetch_role, pin=self.prefetch_pin), self.capability_map)
        if policy is None:
            policy = (await self._aprefetch(messages))[1]
        return self._refusal(request, policy, messages)

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return self._refused(request) or self._capped(request) or handler(request)

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        return (await self._arefused(request) or self._capped(request)
                or await handler(request))

    @property
    def client(self) -> VincClient:
        if self._client is None:
            self._client = VincClient(self._config["api_key"], base_url=self._config["base_url"],
                                      space=self._config["space"])
        return self._client

    @property
    def async_client(self) -> AsyncVincClient:
        if self._async_client is None:
            self._async_client = AsyncVincClient(self._config["api_key"],
                                                 base_url=self._config["base_url"],
                                                 space=self._config["space"])
        return self._async_client

    def _cache_key(self, client: VincClient | AsyncVincClient, query: str) -> tuple:
        return (self._cache_generation, client, client.context_cache_identity, query, self.search_fallback,
                self.max_chars, self.max_excerpts)

    def _cached(self, key: tuple) -> tuple[bool, str | None]:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.cache_seconds:
            return True, hit[1]
        return False, None

    def _keep(self, cache: dict, key: tuple, value: Any) -> None:
        if key[0] != self._cache_generation:
            return
        if key not in cache and len(cache) >= _CACHE_ENTRIES:
            cache.pop(next(iter(cache)))
        cache[key] = value

    def _remember(self, key: tuple, block: str | None) -> None:
        self._keep(self._cache, key, (time.monotonic(), block))

    def _prefetch_key(self, client: VincClient | AsyncVincClient, messages: Any,
                      docs: bool = False) -> tuple:
        return (self._cache_generation, client, client.context_cache_identity,
                self.prefetch_role, self.prefetch_max_chars, self.prefetch_pin,
                id(self.context_policy), docs, _run_marker(messages))

    def _compiles(self, tools: Any) -> bool:
        return self.context_policy is not None or _has_doc_tool(tools)

    def _read_tool(self, tools: Any) -> Any:
        if not _has_doc_tool(tools):
            return False
        return lambda contract: doc_tool_allowed(contract, self.capability_map)

    def _kept_policy(self, client: VincClient | AsyncVincClient,
                     messages: Any) -> RoleToolPolicy | None:
        for docs in (True, False):
            kept = self._prefetched.get(self._prefetch_key(client, messages, docs))
            if kept is not None:
                return kept[1]
        return None

    def _ran(self, key: tuple, fetched: Any, tools: Any) -> tuple[str, RoleToolPolicy]:
        policy = RoleToolPolicy.from_contract(fetched.contract, self.capability_map)
        if tools is not None:
            policy.warn_unmatched(tools)
        self._keep(self._prefetched, key, (fetched.block, policy))
        return fetched.block, policy

    def _prefetch(self, messages: Any, tools: Any = None) -> tuple[str, RoleToolPolicy]:
        key = self._prefetch_key(self.client, messages, _has_doc_tool(tools))
        kept = self._prefetched.get(key)
        if kept is not None:
            return kept
        if self._compiles(tools):
            fetched = role_prefetch(self.client, self.prefetch_role, last_user_text(messages),
                                    policy=self.context_policy,
                                    max_chars=self.prefetch_max_chars, pin=self.prefetch_pin,
                                    read_tool=self._read_tool(tools))
        else:
            fetched = self.client.prefetch_with_contract(
                self.prefetch_role, last_user_text(messages), max_chars=self.prefetch_max_chars,
                pin=self.prefetch_pin)
        return self._ran(key, fetched, tools)

    async def _aprefetch(self, messages: Any, tools: Any = None) -> tuple[str, RoleToolPolicy]:
        key = self._prefetch_key(self.async_client, messages, _has_doc_tool(tools))
        kept = self._prefetched.get(key)
        if kept is not None:
            return kept
        if self._compiles(tools):
            fetched = await arole_prefetch(self.async_client, self.prefetch_role,
                                           last_user_text(messages), policy=self.context_policy,
                                           max_chars=self.prefetch_max_chars,
                                           pin=self.prefetch_pin, read_tool=self._read_tool(tools))
        else:
            fetched = await self.async_client.prefetch_with_contract(
                self.prefetch_role, last_user_text(messages), max_chars=self.prefetch_max_chars,
                pin=self.prefetch_pin)
        return self._ran(key, fetched, tools)

    def _for_role(self, request: ModelRequest, kept: tuple[str, RoleToolPolicy]) -> ModelRequest:
        block, policy = kept
        request = self._with_block(request, block)
        tools = list(getattr(request, "tools", None) or [])
        allowed = policy.allowed(tools)
        return request.override(tools=allowed) if len(allowed) != len(tools) else request

    def clear_cache(self) -> None:
        self._cache.clear()
        self._prefetched.clear()
        self._cache_generation += 1

    def _with_block(self, request: ModelRequest, block: str | None) -> ModelRequest:
        if not block:
            return request
        if hasattr(request, "system_message"):
            return request.override(
                system_message=build_system_message(block, request.system_message))
        base = getattr(request, "system_prompt", None) or ""
        return request.override(system_prompt=build_system_message(block, base).content)

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Any]) -> Any:
        if self.prefetch_role:
            return handler(self._for_role(request, self._prefetch(request.messages, request.tools)))
        query = last_user_text(request.messages)
        key = self._cache_key(self.client, query)
        found, block = self._cached(key)
        if not found:
            block = self.client.get_context(query, search_fallback=self.search_fallback,
                                            max_chars=self.max_chars,
                                            max_excerpts=self.max_excerpts)
            self._remember(key, block)
        return handler(self._with_block(request, block))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[Any]]) -> Any:
        if self.prefetch_role:
            kept = await self._aprefetch(request.messages, request.tools)
            return await handler(self._for_role(request, kept))
        query = last_user_text(request.messages)
        key = self._cache_key(self.async_client, query)
        found, block = self._cached(key)
        if not found:
            block = await self.async_client.get_context(
                query, search_fallback=self.search_fallback, max_chars=self.max_chars,
                max_excerpts=self.max_excerpts)
            self._remember(key, block)
        return await handler(self._with_block(request, block))


class PackageProvider(VincContextMiddleware):

    def __init__(self, package_id: str, *, space: str, client: VincClient | None = None,
                 async_client: AsyncVincClient | None = None, api_key: str | None = None,
                 base_url: str | None = None,
                 max_chars: int = DEFAULT_PACKAGE_MAX_CHARS) -> None:
        super().__init__(client, async_client, api_key=api_key, base_url=base_url,
                         space=package_space(space), max_chars=max_chars, tool_calls_per_run=None)
        self.package_id = package_id

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Any]) -> Any:
        block = self.client.get_package_context(self.package_id, space=self._config["space"],
                                                max_chars=self.max_chars)
        return handler(self._with_block(request, block))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[Any]]) -> Any:
        block = await self.async_client.get_package_context(
            self.package_id, space=self._config["space"], max_chars=self.max_chars)
        return await handler(self._with_block(request, block))
