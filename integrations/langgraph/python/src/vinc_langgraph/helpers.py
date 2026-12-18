from __future__ import annotations

from typing import Any, Iterable, Sequence

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from vinc_client import (AsyncVincClient, VincClient, VincNotFound, VincQuotaExceeded,
                         VincUnavailable, format_brief, format_search)
from vinc_client.context import DEFAULT_MAX_CHARS
from vinc_client.doc_tool import aread_document, read_document
from vinc_client.tools import (BRIEF_DESCRIPTION, BRIEF_NAME, DOC_DESCRIPTION, DOC_NAME,
                               SEARCH_DESCRIPTION, SEARCH_LIMIT_DEFAULT, SEARCH_NAME, BriefArgs,
                               DocArgs, SearchArgs, temporal_options)
from vinc_client.tools import (DOC_PUT_DESCRIPTION, DOC_PUT_NAME, INGEST_DESCRIPTION, INGEST_NAME,
                               DocPutArgs, IngestArgs)
from vinc_client.write_tools import arun_doc_put, arun_ingest, run_doc_put, run_ingest


def last_user_text(messages: str | Sequence[Any]) -> str:
    if isinstance(messages, str):
        return messages.strip()
    for message in reversed(list(messages or [])):
        if isinstance(message, HumanMessage) or getattr(message, "type", "") == "human":
            text = getattr(message, "text", None)
            if callable(text) and not isinstance(text, str):
                text = text()
            return str(text if text is not None else message.content).strip()
    return ""


def get_vinc_context(client: VincClient, messages: str | Sequence[Any], *,
                     search_fallback: bool = True, **fields: Any) -> str | None:
    return client.get_context(last_user_text(messages), search_fallback=search_fallback, **fields)


async def aget_vinc_context(client: AsyncVincClient, messages: str | Sequence[Any], *,
                            search_fallback: bool = True, **fields: Any) -> str | None:
    return await client.get_context(last_user_text(messages), search_fallback=search_fallback,
                                    **fields)


def get_vinc_package_context(client: VincClient, package_id: str, *, space: str,
                             **fields: Any) -> str:
    return client.get_package_context(package_id, space=space, **fields)


async def aget_vinc_package_context(client: AsyncVincClient, package_id: str, *, space: str,
                                    **fields: Any) -> str:
    return await client.get_package_context(package_id, space=space, **fields)


def build_system_message(block: str | None, base: SystemMessage | str | None = None
                         ) -> SystemMessage | None:
    if isinstance(base, str):
        base = SystemMessage(content=base)
    if not block:
        return base
    if base is None:
        return SystemMessage(content=block)
    if isinstance(base.content, str):
        content = f"{base.content}\n{block}" if base.content else block
    else:
        content = [*base.content_blocks, {"type": "text", "text": block}]
    return base.model_copy(update={"content": content})


def prefetch(client: VincClient, role_id: str, task: str, **fields: Any) -> str:
    return client.prefetch(role_id, task, **fields)


async def aprefetch(client: AsyncVincClient, role_id: str, task: str, **fields: Any) -> str:
    return await client.prefetch(role_id, task, **fields)


_DOWN = "Vinc is not available right now ({code}); answer without it."
_MISSING = "Vinc found nothing for that ({code}); try a different query."


def create_vinc_tools(client: VincClient | None = None,
                      async_client: AsyncVincClient | None = None, *,
                      max_chars: int = DEFAULT_MAX_CHARS,
                      documents: bool = False, writes: bool = False) -> list[StructuredTool]:
    if client is None and async_client is None:
        raise ValueError("pass a VincClient, an AsyncVincClient, or both")
    client = client.without_retries() if client is not None else None
    async_client = async_client.without_retries() if async_client is not None else None

    def brief(query: str, mode: str | None = None, historical: bool | None = None,
                     as_of: str | None = None, known_at: str | None = None) -> str:
        try:
            return (format_brief(client.brief(query, **temporal_options(mode, historical, as_of, known_at)), max_chars=max_chars)  # type: ignore[union-attr]
                    or "Vinc has no single node for that; try vinc_search.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return _DOWN.format(code=exc.code)
        except VincNotFound as exc:
            if exc.code != "not_found":
                raise
            return _MISSING.format(code=exc.code)

    async def abrief(query: str, mode: str | None = None, historical: bool | None = None,
                     as_of: str | None = None, known_at: str | None = None) -> str:
        try:
            return (format_brief(await async_client.brief(query, **temporal_options(mode, historical, as_of, known_at)), max_chars=max_chars)  # type: ignore[union-attr]
                    or "Vinc has no single node for that; try vinc_search.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return _DOWN.format(code=exc.code)
        except VincNotFound as exc:
            if exc.code != "not_found":
                raise
            return _MISSING.format(code=exc.code)

    def search(query: str, limit: int = SEARCH_LIMIT_DEFAULT, mode: str | None = None,
                      historical: bool | None = None, as_of: str | None = None,
                      known_at: str | None = None) -> str:
        try:
            return (format_search(client.search(query, limit=limit, **temporal_options(mode, historical, as_of, known_at)),  # type: ignore[union-attr]
                                  max_chars=max_chars, limit=limit) or "No matches in Vinc.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return _DOWN.format(code=exc.code)

    async def asearch(query: str, limit: int = SEARCH_LIMIT_DEFAULT, mode: str | None = None,
                      historical: bool | None = None, as_of: str | None = None,
                      known_at: str | None = None) -> str:
        try:
            return (format_search(await async_client.search(query, limit=limit, **temporal_options(mode, historical, as_of, known_at)),  # type: ignore[union-attr]
                                  max_chars=max_chars, limit=limit) or "No matches in Vinc.")
        except (VincUnavailable, VincQuotaExceeded) as exc:
            return _DOWN.format(code=exc.code)

    def doc_get(doc_id: str, start: int | None = None, end: int | None = None,
                section: str | None = None) -> str:
        return read_document(client, doc_id, start=start, end=end, section=section)

    async def adoc_get(doc_id: str, start: int | None = None, end: int | None = None,
                       section: str | None = None) -> str:
        return await aread_document(async_client, doc_id, start=start, end=end, section=section)

    tools = [
        StructuredTool.from_function(
            func=brief if client else None, coroutine=abrief if async_client else None,
            name=BRIEF_NAME, args_schema=BriefArgs, description=BRIEF_DESCRIPTION),
        StructuredTool.from_function(
            func=search if client else None, coroutine=asearch if async_client else None,
            name=SEARCH_NAME, args_schema=SearchArgs, description=SEARCH_DESCRIPTION),
    ]
    if documents:
        tools.append(StructuredTool.from_function(
            func=doc_get if client else None, coroutine=adoc_get if async_client else None,
            name=DOC_NAME, args_schema=DocArgs, description=DOC_DESCRIPTION))
    if writes:
        tools += _write_tools(client, async_client)
    return tools


def _write_tools(client: VincClient | None, async_client: AsyncVincClient | None) -> list[StructuredTool]:
    def ingest(nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None) -> str:
        return run_ingest(client, nodes, edges)

    async def aingest(nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None) -> str:
        return await arun_ingest(async_client, nodes, edges)

    def doc_put(text: str, doc_id: str | None = None, title: str | None = None,
                valid_from: str | None = None, expected_content_hash: str | None = None) -> str:
        return run_doc_put(client, text, doc_id, title, valid_from, expected_content_hash)

    async def adoc_put(text: str, doc_id: str | None = None, title: str | None = None,
                       valid_from: str | None = None,
                       expected_content_hash: str | None = None) -> str:
        return await arun_doc_put(async_client, text, doc_id, title, valid_from,
                                  expected_content_hash)

    return [
        StructuredTool.from_function(
            func=ingest if client else None, coroutine=aingest if async_client else None,
            name=INGEST_NAME, args_schema=IngestArgs, description=INGEST_DESCRIPTION),
        StructuredTool.from_function(
            func=doc_put if client else None, coroutine=adoc_put if async_client else None,
            name=DOC_PUT_NAME, args_schema=DocPutArgs, description=DOC_PUT_DESCRIPTION),
    ]


def record_episode(client: VincClient, title: str, **fields: Any) -> dict[str, Any]:
    return client.record_episode(title, **fields)


async def arecord_episode(client: AsyncVincClient, title: str, **fields: Any) -> dict[str, Any]:
    return await client.record_episode(title, **fields)


def record_run(client: VincClient, run_id: str, *, role: str, outcome: str,
               **fields: Any) -> dict[str, Any]:
    return client.record_run(run_id, role=role, outcome=outcome, **fields)


async def arecord_run(client: AsyncVincClient, run_id: str, *, role: str, outcome: str,
                      **fields: Any) -> dict[str, Any]:
    return await client.record_run(run_id, role=role, outcome=outcome, **fields)


__all__ = ["last_user_text", "get_vinc_context", "aget_vinc_context",
           "build_system_message", "create_vinc_tools", "record_episode", "arecord_episode",
           "get_vinc_package_context", "aget_vinc_package_context", "write_package", "awrite_package",
           "prefetch", "aprefetch"]


def write_package(client: VincClient, question: str, conclusion: str, *,
                  claims: Iterable[dict[str, Any]], produced_by: str, run_id: str,
                  space: str, **fields: Any) -> dict[str, Any]:
    return client.write_package(question, conclusion, claims=claims, produced_by=produced_by,
                                run_id=run_id, space=space, **fields)


async def awrite_package(client: AsyncVincClient, question: str, conclusion: str, *,
                         claims: Iterable[dict[str, Any]], produced_by: str, run_id: str,
                         space: str, **fields: Any) -> dict[str, Any]:
    return await client.write_package(question, conclusion, claims=claims, produced_by=produced_by,
                                      run_id=run_id, space=space, **fields)
