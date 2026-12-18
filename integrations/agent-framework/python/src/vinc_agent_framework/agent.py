from __future__ import annotations

import uuid
from typing import Any, Mapping, Sequence

from agent_framework import Agent
from vinc_client import AsyncVincClient
from vinc_client.agent_plan import (AgentPlan, AgentRun, afinish_run, aplan_agent, failed_run,
                                    run_result)
from vinc_client.output_gate import OutputGateStopped, delivered_result
from vinc_client.prefetch import DEFAULT_PREFETCH_MAX_CHARS
from vinc_client.tools import TOOL_CALLS_PER_RUN

from .output_gate import VincOutputGateMiddleware
from .provider import VincContextProvider

HOST = "agent-framework"


class VincAgent:

    def __init__(self, agent: Any, plan: AgentPlan, *, client: AsyncVincClient, record: bool,
                 space: str | None, owns_client: bool) -> None:
        self.agent, self.plan = agent, plan
        self.client = client
        self._record, self._space, self._owns_client = record, space, owns_client

    async def run(self, task: Any, *, run_id: str | None = None, **kwargs: Any) -> AgentRun:
        rid = run_id or "run-" + uuid.uuid4().hex[:12]
        try:
            response = await self.agent.run(task, **kwargs)
        except OutputGateStopped as stopped:
            result = run_result(self.plan, rid, None, stopped.result)
        except Exception:
            if self._record:
                await afinish_run(self.client, failed_run(self.plan, rid), host=HOST,
                                  space=self._space)
            raise
        else:
            text = getattr(response, "text", None)
            text = text if isinstance(text, str) else None
            result = run_result(self.plan, rid, text, delivered_result(text))
        if self._record:
            await afinish_run(self.client, result, host=HOST, space=self._space)
        return result

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()


async def build_agent(address: str, chat_client: Any, *, tools: Sequence[Any] = (),
                      client: AsyncVincClient | None = None, api_key: str | None = None,
                      base_url: str | None = None, space: str | None = None,
                      instructions: str | None = None,
                      capability_map: Mapping[str, str] | None = None, record: bool = True,
                      tool_calls_per_run: int | None = TOOL_CALLS_PER_RUN,
                      name: str | None = None,
                      prefetch_max_chars: int = DEFAULT_PREFETCH_MAX_CHARS,
                      **agent_kwargs: Any) -> VincAgent:
    owns = client is None
    client = client or AsyncVincClient(api_key, base_url=base_url, space=space)
    try:
        plan = await aplan_agent(client, address, space=space, capability_map=capability_map)
    except BaseException:
        if owns:
            await client.aclose()
        raise
    provider = VincContextProvider(client, prefetch_role=plan.role_id,
                                   prefetch_pin=plan.pin or None, expose_tools=True,
                                   expose_writes=plan.may_write and not client.read_only,
                                   capability_map=capability_map,
                                   tool_calls_per_run=tool_calls_per_run,
                                   prefetch_max_chars=prefetch_max_chars)
    agent = Agent(chat_client, instructions=instructions, tools=list(tools),
                  name=name or plan.role_id.split(":", 1)[1], context_providers=[provider],
                  middleware=[VincOutputGateMiddleware(plan.gate),
                              *agent_kwargs.pop("middleware", ())], **agent_kwargs)
    return VincAgent(agent, plan, client=client, record=record, space=space, owns_client=owns)
