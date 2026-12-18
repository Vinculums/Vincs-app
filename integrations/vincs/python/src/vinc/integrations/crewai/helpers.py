from __future__ import annotations

from typing import Any, Iterable

from vinc.sdk import AsyncVincClient, VincClient


def prefetch(client: VincClient, role_id: str, task: str, **fields: Any) -> str:
    return client.prefetch(role_id, task, **fields)


async def aprefetch(client: AsyncVincClient, role_id: str, task: str, **fields: Any) -> str:
    return await client.prefetch(role_id, task, **fields)


def get_vinc_package_context(client: VincClient, package_id: str, *, space: str,
                             **fields: Any) -> str:
    return client.get_package_context(package_id, space=space, **fields)


async def aget_vinc_package_context(client: AsyncVincClient, package_id: str, *, space: str,
                                    **fields: Any) -> str:
    return await client.get_package_context(package_id, space=space, **fields)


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
