from __future__ import annotations

import asyncio
import contextvars
import threading
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from crewai import Agent
from crewai.tools import BaseTool
from pydantic import PrivateAttr

from vinc.sdk import AsyncVincClient, VincClient
from vinc.sdk.context import DEFAULT_MAX_CHARS
from vinc.sdk.package import DEFAULT_PACKAGE_MAX_CHARS
from vinc.sdk.package import package_space as _checked_space
from vinc.sdk.prefetch import DEFAULT_PREFETCH_MAX_CHARS, RolePrefetch
from vinc.sdk.tool_policy import RoleToolPolicy
from vinc.sdk.tools import TOOL_CALLS_PER_RUN, ToolCallCap

from .tools import create_vinc_tools

_OWN_FIELDS = ("role", "goal", "backstory")


def _bullet(item: Any) -> str:
    if isinstance(item, Mapping) and set(item) == {"action", "reason"}:
        return f"- {item['action']}: {item['reason']}"
    return f"- {item}"


def role_fields(contract: Mapping[str, Any]) -> dict[str, str]:
    props = contract.get("props")
    role_id = contract.get("id")
    if not contract.get("found", True) or not isinstance(props, Mapping) or not role_id:
        raise ValueError("not a role contract; read it with client.role(role_id)")
    mission = props.get("mission")
    if not isinstance(mission, str) or not mission.strip():
        raise ValueError(f"role {role_id} has no mission")
    title = str(props.get("job_title") or contract.get("title") or role_id).strip()
    lines = [f"You act as the Vinc role {role_id} ({title}).", "", "Never:"]
    lines += [_bullet(item) for item in props.get("never") or []] or ["- (none)"]
    lines += ["", "Only a person does these. Propose them and stop; do not do them:"]
    lines += [_bullet(item) for item in props.get("person_only") or []] or ["- (none)"]
    return {"role": title, "goal": " ".join(mission.split()), "backstory": "\n".join(lines)}


@dataclass(eq=False)
class _Binding:
    client: VincClient | None
    async_client: AsyncVincClient | None
    role_id: str
    prefetch_max_chars: int
    prefetch_pin: str | None
    expose_tools: bool
    tool_calls_per_run: int | None
    max_chars: int
    package_id: str | None
    package_space: str | None
    package_max_chars: int
    capability_map: Mapping[str, str] | None


@dataclass(eq=False)
class _Run:
    agent: "VincAgent"
    task: Any
    block: str
    policy: RoleToolPolicy
    vinc_tools: list[Any]
    warned: bool = False
    stopped: BaseException | None = None
    used: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def held(self, name: str) -> str | None:
        with self.lock:
            position, self.used = self.used, self.used + 1
        if self.policy.over_budget(position):
            return self.policy.budget_message()
        if not self.policy.allows(name):
            return self.policy.refusal(name)
        return None


class _RunTool(BaseTool):
    _original: Any = PrivateAttr(default=None)
    _vinc_run: Any = PrivateAttr(default=None)

    @classmethod
    def wrap(cls, original: Any, run: _Run) -> "_RunTool":
        fields = {"name": original.name, "description": original.description,
                  "args_schema": original.args_schema}
        for key in ("result_as_answer", "cache_function"):
            if hasattr(original, key):
                fields[key] = getattr(original, key)
        tool = cls(**fields)
        tool._original, tool._vinc_run = original, run
        return tool

    def _run(self, **kwargs: Any) -> Any:
        return self._vinc_run.held(self.name) or self._original.run(**kwargs)

    async def _arun(self, **kwargs: Any) -> Any:
        held = self._vinc_run.held(self.name)
        if held:
            return held
        if type(self._original)._arun is BaseTool._arun:
            return await asyncio.to_thread(self._original.run, **kwargs)
        return await self._original.arun(**kwargs)


_RUN: contextvars.ContextVar[_Run | None] = contextvars.ContextVar("vinc_crewai_run", default=None)


def current_run() -> _Run | None:
    return _RUN.get()


def _task_text(task: Any) -> str:
    return str(getattr(task, "description", "") or "").strip()


def _with_block(block: str, context: str | None) -> str:
    return f"{block}\n\n{context}" if context else block


class VincAgent(Agent):

    _vinc: _Binding | None = PrivateAttr(default=None)

    @property
    def vinc_role_id(self) -> str | None:
        return self._vinc.role_id if self._vinc else None

    def copy(self) -> "VincAgent":  # type: ignore[override]
        clone = super().copy()
        clone._vinc = self._vinc
        return clone

    def _binding(self) -> _Binding:
        if self._vinc is None:
            raise RuntimeError("this VincAgent is bound to no role; build it with create_agent")
        return self._vinc

    def _rejoin(self, task: Any) -> _Run | None:
        run = _RUN.get()
        if run is None or run.agent is not self or run.task is not task:
            return None
        if run.stopped is not None:
            raise run.stopped
        return run

    def _start(self, task: Any, fetched: RolePrefetch, package: str | None) -> _Run:
        binding = self._binding()
        policy = RoleToolPolicy.from_contract(fetched.contract, binding.capability_map)
        tools = (create_vinc_tools(binding.client, binding.async_client, max_chars=binding.max_chars,
                                   cap=ToolCallCap(binding.tool_calls_per_run))
                 if binding.expose_tools else [])
        block = fetched.block if package is None else f"{fetched.block}\n\n{package}"
        return _Run(self, task, block, policy, tools)

    def _prefetch(self, task: Any) -> tuple[RolePrefetch, str | None]:
        binding = self._binding()
        if binding.client is None:
            raise RuntimeError("this agent was built with an async client only; use the async run")
        fetched = binding.client.prefetch_with_contract(
            binding.role_id, _task_text(task), max_chars=binding.prefetch_max_chars,
            pin=binding.prefetch_pin)
        package = (binding.client.get_package_context(
            binding.package_id, space=binding.package_space, max_chars=binding.package_max_chars)
            if binding.package_id else None)
        return fetched, package

    async def _aprefetch(self, task: Any) -> tuple[RolePrefetch, str | None]:
        binding = self._binding()
        client = binding.async_client
        if client is None:
            return await asyncio.to_thread(self._prefetch, task)
        fetched = await client.prefetch_with_contract(
            binding.role_id, _task_text(task), max_chars=binding.prefetch_max_chars,
            pin=binding.prefetch_pin)
        package = (await client.get_package_context(
            binding.package_id, space=binding.package_space, max_chars=binding.package_max_chars)
            if binding.package_id else None)
        return fetched, package

    def execute_task(self, task: Any, context: str | None = None,
                     tools: list[Any] | None = None) -> Any:
        if self._rejoin(task) is not None:
            return super().execute_task(task, context, tools)
        run = self._start(task, *self._prefetch(task))
        token = _RUN.set(run)
        try:
            return super().execute_task(task, _with_block(run.block, context), tools)
        finally:
            _RUN.reset(token)

    async def aexecute_task(self, task: Any, context: str | None = None,
                            tools: list[Any] | None = None) -> Any:
        if self._rejoin(task) is not None:
            return await super().aexecute_task(task, context, tools)
        run = self._start(task, *(await self._aprefetch(task)))
        token = _RUN.set(run)
        try:
            return await super().aexecute_task(task, _with_block(run.block, context), tools)
        finally:
            _RUN.reset(token)

    def create_agent_executor(self, tools: list[Any] | None = None, task: Any = None) -> None:
        run = _RUN.get()
        if run is None or run.agent is not self:
            return super().create_agent_executor(tools=tools, task=task)
        given = list(tools if tools is not None else self.tools or [])
        if run.vinc_tools:
            added = {getattr(t, "name", None) for t in run.vinc_tools}
            given = [t for t in given if getattr(t, "name", None) not in added]
            given += run.vinc_tools
        if not run.warned:
            run.warned = True
            run.policy.warn_unmatched(given)
        allowed = run.policy.allowed(given)
        if run.policy.holds_tools or run.policy.tool_calls is not None:
            allowed = [_RunTool.wrap(tool, run) for tool in allowed]
        return super().create_agent_executor(tools=allowed, task=task)

    def kickoff(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        raise NotImplementedError(_NO_KICKOFF)

    def kickoff_async(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        raise NotImplementedError(_NO_KICKOFF)

    async def akickoff(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        raise NotImplementedError(_NO_KICKOFF)


_NO_KICKOFF = ("A VincAgent reads its role before each task; Agent.kickoff would run without "
               "it. Give the agent a Task and run it in a Crew.")


def create_agent(client: VincClient, role_id: str, *, llm: Any = None, tools: Sequence[Any] = (),
                 async_client: AsyncVincClient | None = None,
                 prefetch_max_chars: int = DEFAULT_PREFETCH_MAX_CHARS,
                 prefetch_pin: str | None = None, expose_tools: bool = False,
                 tool_calls_per_run: int | None = TOOL_CALLS_PER_RUN,
                 max_chars: int = DEFAULT_MAX_CHARS, package_id: str | None = None,
                 package_space: str | None = None,
                 package_max_chars: int = DEFAULT_PACKAGE_MAX_CHARS,
                 capability_map: Mapping[str, str] | None = None,
                 **agent_kwargs: Any) -> VincAgent:
    taken = sorted(set(agent_kwargs) & set(_OWN_FIELDS))
    if taken:
        raise TypeError(f"create_agent sets {', '.join(taken)} from the role contract")
    if (package_id is None) != (package_space is None):
        raise ValueError("package_id and package_space go together")
    contract = client.role(role_id, pin=prefetch_pin)
    return _bind(contract, client, async_client, llm=llm, tools=tools,
                 prefetch_max_chars=prefetch_max_chars, prefetch_pin=prefetch_pin,
                 expose_tools=expose_tools, tool_calls_per_run=tool_calls_per_run,
                 max_chars=max_chars, package_id=package_id, package_space=package_space,
                 package_max_chars=package_max_chars, capability_map=capability_map,
                 agent_kwargs=agent_kwargs)


def _bind(contract: Mapping[str, Any], client: VincClient | None,
          async_client: AsyncVincClient | None, *, llm: Any, tools: Sequence[Any],
          prefetch_max_chars: int, prefetch_pin: str | None, expose_tools: bool,
          tool_calls_per_run: int | None, max_chars: int, package_id: str | None,
          package_space: str | None, package_max_chars: int,
          capability_map: Mapping[str, str] | None, agent_kwargs: Mapping[str, Any]) -> VincAgent:
    agent = VincAgent(**role_fields(contract), llm=llm, tools=list(tools), **agent_kwargs)
    agent._vinc = _Binding(
        client=client, async_client=async_client, role_id=str(contract["id"]),
        prefetch_max_chars=prefetch_max_chars, prefetch_pin=prefetch_pin,
        expose_tools=expose_tools, tool_calls_per_run=tool_calls_per_run, max_chars=max_chars,
        package_id=package_id,
        package_space=None if package_space is None else _checked_space(package_space),
        package_max_chars=package_max_chars, capability_map=capability_map)
    return agent
