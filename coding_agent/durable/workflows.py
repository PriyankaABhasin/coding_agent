"""The workflows (docs/TEMPORAL_PLAN.md, phases 4 and 5).

    RunWorkflow          one per request: the stages, in order. The agents of a stage run at the same time.
     |- AgentWorkflow    one per agent (a child workflow): the plan / act / observe loop, durable.

Workflow code is replayed after a crash, so it must give the same result each time. This code has no
model call, no file access, no clock and no random number. All of that is in the activities
(activities.py). The workflow only decides the order. It holds pointers and small facts, never a
state. Do not change the order or the number of the steps of a workflow that is running without
`workflow.patched(...)` (section 4 of the plan). Tests/test_workflows.py replays a saved history to
catch such a change.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, ChildWorkflowError

with workflow.unsafe.imports_passed_through():  # these modules do I/O at import or use it later: not run in the sandbox
    from .. import pipeline
    from ..store import Pointer
    from .activities import (
        MODEL_OPTIONS, OUT_OF_CREDITS, QUICK_OPTIONS, TOOL_OPTIONS, Activities, AgentConfig, AgentResult, CollectInput,
        CommitInput, EmitInput, FinishInput, PrepareInput, ReopenInput, StateRef, StepInput, ToolInput, TurnResult,
    )

CONTINUE_AS_NEW_TURNS = 150  # after this many turns, a new run of the workflow takes over with a short history


# ---- AgentWorkflow ---------------------------------------------------------------------------------


@dataclass
class AgentInput:
    config: AgentConfig
    request: str = ""  # the request of the user. Used to build the first task.
    max_turns: int = 25  # turns allowed from the start of this run of the agent
    pointer: Pointer | None = None  # continue from this saved state (a retry, or continue-as-new). None: start.
    turns: int = 0  # turns of that state
    turn_limit: int | None = None  # the absolute limit. Set by continue-as-new, so the limit does not move.
    continue_after_turns: int = CONTINUE_AS_NEW_TURNS  # a new run of the workflow takes over after this many turns


class Stopped(Exception):
    """The user pressed Stop while the workflow waited."""


@workflow.defn
class AgentWorkflow:
    """One agent: model turns, tool calls and checks, one activity each, until the agent ends."""

    def __init__(self) -> None:
        self._status = "starting"  # running | paused_no_credits | done | ...
        self._turns = 0
        self._resume = False
        self._stop = False

    @workflow.signal
    def resume(self) -> None:
        """After a top-up: continue at the same step."""
        self._resume = True

    @workflow.signal
    def stop(self) -> None:
        self._stop = True

    @workflow.query
    def progress(self) -> dict[str, Any]:
        return {"status": self._status, "turns": self._turns}

    @workflow.run
    async def run(self, inp: AgentInput) -> AgentResult:
        config = inp.config
        if inp.pointer is None:
            ref = await workflow.execute_activity_method(Activities.prepare_agent, PrepareInput(config, inp.request), **QUICK_OPTIONS)
            pointer, turns = ref.pointer, ref.turns
        else:
            pointer, turns = inp.pointer, inp.turns
        limit = inp.turn_limit if inp.turn_limit is not None else turns + inp.max_turns
        start_turns = turns
        self._status, self._turns = "running", turns
        action, calls = "model", []

        try:
            while True:
                if action == "model":
                    if self._stop:
                        return await self._finish(config, pointer, "stopped", "stopped by the user.", False)
                    if turns >= limit:
                        return await self._finish(config, pointer, "max_turns", f"reached the limit of {limit} turns.", False)
                    if turns - start_turns >= inp.continue_after_turns or workflow.info().is_continue_as_new_suggested():
                        workflow.continue_as_new(AgentInput(config, inp.request, inp.max_turns, pointer, turns, limit, inp.continue_after_turns))
                    step: TurnResult = await self._call(config, Activities.model_turn, StepInput(config, pointer), MODEL_OPTIONS)
                    pointer, turns, action, calls = step.pointer, step.turns, step.action, step.calls
                    self._turns = turns
                elif action == "tools":
                    for call in calls:  # one at a time, in the order of the model: tools can change the same files
                        await self._call(config, Activities.run_tool, ToolInput(config, call), TOOL_OPTIONS)
                    ref = await self._call(config, Activities.commit_tools, CommitInput(config, pointer, calls), QUICK_OPTIONS)
                    pointer, action = ref.pointer, "model"
                elif action == "check":
                    step = await self._call(config, Activities.run_gates, StepInput(config, pointer), TOOL_OPTIONS)
                    pointer, action = step.pointer, step.action
                else:  # "end"
                    return await self._finish(config, pointer, step.status or "done", step.error, step.final)
        except Stopped:
            return await self._finish(config, pointer, "stopped", "stopped by the user.", False)
        except _Ended as ended:  # an activity failed for good
            return await self._finish(config, pointer, ended.status, ended.message, ended.final)

    async def _call(self, config: AgentConfig, fn: Any, arg: Any, options: dict[str, Any]) -> Any:
        """Run an activity. At OutOfCredits, pause until the `resume` signal, then run the same step again."""
        while True:
            try:
                return await workflow.execute_activity_method(fn, arg, **options)
            except ActivityError as error:
                cause = error.cause
                kind = cause.type if isinstance(cause, ApplicationError) else None
                if kind == OUT_OF_CREDITS:
                    await self._wait_for_funds(config, str(cause.message))
                    continue
                message = str(getattr(cause, "message", None) or cause)
                # A bad request fails again if sent again: the agent ends as failed. Anything else (the
                # retries ran out) can continue later, so the state is kept as it is.
                raise _Ended("failed" if kind in ("BadRequest", "StateError") else "api_error", message,
                             final=kind in ("BadRequest", "StateError")) from error

    async def _wait_for_funds(self, config: AgentConfig, message: str) -> None:
        self._status = "paused_no_credits"
        await self._emit(config, {"kind": "paused", "reason": "out_of_credits", "message": message})
        await workflow.wait_condition(lambda: self._resume or self._stop)  # waiting costs nothing
        if self._stop:
            raise Stopped()
        self._resume = False
        self._status = "running"
        await self._emit(config, {"kind": "resumed"})

    async def _emit(self, config: AgentConfig, event: dict[str, Any]) -> None:
        await workflow.execute_activity_method(
            Activities.emit_event, EmitInput(config.run_id, {**event, "agent": config.agent}), **QUICK_OPTIONS)

    async def _finish(self, config: AgentConfig, pointer: Pointer, status: str, error: str | None, final: bool) -> AgentResult:
        self._status = status
        return await workflow.execute_activity_method(
            Activities.finish_agent, FinishInput(config, pointer, status, error, final), **QUICK_OPTIONS)


class _Ended(Exception):
    def __init__(self, status: str, message: str, final: bool):
        super().__init__(message)
        self.status, self.message, self.final = status, message, final


# ---- RunWorkflow -----------------------------------------------------------------------------------


@dataclass
class RunInput:
    run_id: str
    request: str
    model: str
    compat: bool = False
    include_coder: bool = False
    max_turns: int = 25
    max_tokens: int = 16000
    effort: str = "high"


@dataclass
class RunSummary:
    status: str  # done | stopped
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)


@workflow.defn
class RunWorkflow:
    """The whole flow for one request. A failed agent does not end the run: the run waits for a person to
    choose Retry or Skip for that agent (status needs_attention), while the other agents go on."""

    def __init__(self) -> None:
        self._agents: dict[str, dict[str, Any]] = {}
        self._children: dict[str, Any] = {}  # agent -> the handle of its running child workflow
        self._decisions: dict[str, str] = {}  # agent -> "retry" | "skip"
        self._stop = False
        self._status = "starting"

    @workflow.signal
    async def resume(self) -> None:
        """After a top-up: tell every agent that waits for credit to continue. The others ignore it."""
        for handle in list(self._children.values()):
            try:
                await handle.signal(AgentWorkflow.resume)
            except Exception:  # the child ended a moment ago
                pass

    @workflow.signal
    def retry_agent(self, name: str) -> None:
        if self._agents.get(name, {}).get("status") == "needs_attention":
            self._decisions[name] = "retry"

    @workflow.signal
    def skip_agent(self, name: str) -> None:
        if self._agents.get(name, {}).get("status") == "needs_attention":
            self._decisions[name] = "skip"

    @workflow.signal
    async def stop(self) -> None:
        self._stop = True
        for handle in list(self._children.values()):
            try:
                await handle.signal(AgentWorkflow.stop)
            except Exception:
                pass

    @workflow.query
    def status(self) -> dict[str, Any]:
        return {"status": self._status, "agents": self._agents}

    @workflow.run
    async def run(self, inp: RunInput) -> RunSummary:
        stages = [list(s) for s in pipeline.STAGES] + ([["coder"]] if inp.include_coder else [])
        for name in (a for stage in stages for a in stage):
            self._agents[name] = {"status": "waiting", "workflow_id": None, "attempts": 0, "turns": 0, "error": None}
        self._status = "running"
        await self._emit(inp, {"kind": "run_start", "request": inp.request, "agents": list(self._agents), "model": inp.model})

        for stage in stages:
            await asyncio.gather(*[self._agent(inp, name) for name in stage])  # the agents of a stage at the same time
            if self._stop:
                break
        self._status = "stopped" if self._stop else "done"
        await self._emit(inp, {"kind": "run_done", "status": self._status, "error": None})
        return RunSummary(self._status, self._agents)

    async def _agent(self, inp: RunInput, name: str) -> None:
        """Run one agent to its end. After a failure, wait for the person: Retry runs it again from its saved state."""
        record = self._agents[name]
        config = AgentConfig(inp.run_id, name, inp.model, inp.compat, inp.max_tokens, inp.effort)
        pointer: Pointer | None = None
        turns = 0
        if self._stop:
            record["status"] = "skipped"
            return
        while True:
            record["attempts"] += 1
            record["status"] = "running"
            workflow_id = f"{inp.run_id}-{name}-{record['attempts']}"
            record["workflow_id"] = workflow_id
            await self._emit(inp, {"kind": "stage", "agent": name, "status": "running", "workflow_id": workflow_id})
            result = await self._run_child(inp, config, workflow_id, pointer, turns)
            record["turns"], record["error"] = result.turns, result.error
            if result.status == "done":
                record["status"] = "done"
                await workflow.execute_activity_method(Activities.collect_prd, CollectInput(config, result.pointer), **QUICK_OPTIONS)
                return
            if result.status == "stopped" or self._stop:
                record["status"] = "stopped"
                return
            # The agent failed. Do not end the run: wait for the person.
            record["status"] = "needs_attention"
            await self._emit(inp, {"kind": "needs_attention", "agent": name, "error": result.error, "agent_status": result.status})
            await workflow.wait_condition(lambda: name in self._decisions or self._stop)
            decision = self._decisions.pop(name, "stop")
            if decision != "retry":
                record["status"] = "skipped" if decision == "skip" else "stopped"
                await self._emit(inp, {"kind": "stage", "agent": name, "status": record["status"]})
                return
            if result.pointer is not None:  # continue the agent from its last state. It does not start again.
                ref: StateRef = await workflow.execute_activity_method(
                    Activities.reopen_agent, ReopenInput(config, result.pointer), **QUICK_OPTIONS)
                pointer, turns = ref.pointer, ref.turns

    async def _run_child(self, inp: RunInput, config: AgentConfig, workflow_id: str, pointer: Pointer | None, turns: int) -> AgentResult:
        child = AgentInput(config, inp.request, inp.max_turns, pointer, turns)
        try:
            handle = await workflow.start_child_workflow(AgentWorkflow.run, child, id=workflow_id)
            self._children[config.agent] = handle
            return await handle
        except ChildWorkflowError as error:  # the agent workflow failed with an error, not with a result
            return AgentResult(config.agent, "failed", str(getattr(error.cause, "message", None) or error.cause), turns, pointer=pointer)
        finally:
            self._children.pop(config.agent, None)

    async def _emit(self, inp: RunInput, event: dict[str, Any]) -> None:
        await workflow.execute_activity_method(Activities.emit_event, EmitInput(inp.run_id, event), **QUICK_OPTIONS)


WORKFLOWS = [AgentWorkflow, RunWorkflow]
