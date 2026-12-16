"""The activities of the agent workflows (docs/TEMPORAL_PLAN.md, phase 3).

An activity is one step that has effects: a model call, a tool call, a file written. Temporal
records the result of each one. The steps are the functions of loop.py (ask_model, record_turn,
execute_call, commit_results, check_end), each in its own activity.

What goes through Temporal is small: a `Pointer` to the saved state, never the state. The state is
read from the run store and the new state is written under a new key (the claim check pattern).
Each activity is safe to run twice: it reads the state at the pointer it was given and never changes
a file that exists.

A model error is raised as an ApplicationError whose `type` is the name in errors.py. The retry
policy of the model activity does not retry OutOfCredits or BadRequest. The workflow sees the type
and pauses at OutOfCredits.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, Callable

from temporalio import activity
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from .. import loop, pipeline
from ..agents import get_agent
from ..errors import ModelError
from ..store import Pointer, RunStore, StoreError
from ..tools import ToolResult, graph
from ..tools.paths import use_workspace
from .events import EventLog

TASK_QUEUE = "coding-agent"
# A heartbeat tells the server that an attempt is alive. If none comes within HEARTBEAT_SECONDS, the server
# decides that the worker died and gives the step to another worker. A ticker sends one a few times in that time.
# The default is for real runs. The kill test sets a short time in the environment of its worker.
HEARTBEAT_SECONDS = int(os.environ.get("CODING_AGENT_HEARTBEAT_SECONDS", "60"))
KEEP_ALIVE_SECONDS = max(1, HEARTBEAT_SECONDS // 6)
OUT_OF_CREDITS = "OutOfCredits"

# ---- options and retry policies. The workflow uses these when it starts an activity. ------------
# A tool error is a normal result (the model reads it), so a tool activity is retried only after a crash.
MODEL_OPTIONS: dict[str, Any] = dict(
    start_to_close_timeout=timedelta(minutes=15),
    heartbeat_timeout=timedelta(seconds=HEARTBEAT_SECONDS),
    retry_policy=RetryPolicy(initial_interval=timedelta(seconds=2), backoff_coefficient=2.0,
                             maximum_interval=timedelta(minutes=2), maximum_attempts=8,
                             non_retryable_error_types=["OutOfCredits", "BadRequest", "StateError"]),
)
TOOL_OPTIONS: dict[str, Any] = dict(
    start_to_close_timeout=timedelta(minutes=30),  # run_tests can be slow
    heartbeat_timeout=timedelta(seconds=HEARTBEAT_SECONDS),
    retry_policy=RetryPolicy(maximum_attempts=3, non_retryable_error_types=["StateError"]),
)
QUICK_OPTIONS: dict[str, Any] = dict(  # file work in the store
    start_to_close_timeout=timedelta(minutes=2),
    retry_policy=RetryPolicy(maximum_attempts=5, non_retryable_error_types=["StateError"]),
)


# ---- what goes in and out of the activities. Plain data, small. ------------------------------------


@dataclass
class AgentConfig:
    """The fixed settings of one agent run. The same in every activity of the run."""
    run_id: str
    agent: str
    model: str
    compat: bool = False
    max_tokens: int = 16000
    effort: str = "high"
    run_tests: bool = False


@dataclass
class StateRef:
    pointer: Pointer
    turns: int = 0


@dataclass
class PrepareInput:
    config: AgentConfig
    request: str


@dataclass
class StepInput:
    config: AgentConfig
    pointer: Pointer


@dataclass
class TurnResult:
    """What came of a step. action: model | tools | check | end (see loop.Step)."""
    pointer: Pointer
    turns: int
    action: str
    calls: list[dict[str, Any]] = field(default_factory=list)
    status: str | None = None  # when action is "end"
    error: str | None = None
    final: bool = False


@dataclass
class ToolInput:
    config: AgentConfig
    call: dict[str, Any]


@dataclass
class ToolDone:
    call_id: str
    is_error: bool


@dataclass
class CommitInput:
    config: AgentConfig
    pointer: Pointer
    calls: list[dict[str, Any]]


@dataclass
class FinishInput:
    config: AgentConfig
    pointer: Pointer
    status: str
    error: str | None = None
    final: bool = False


@dataclass
class AgentResult:
    """How an agent ended. This is the result of AgentWorkflow."""
    agent: str
    status: str  # done | failed | refused | stopped | max_turns | api_error
    error: str | None = None
    turns: int = 0
    files: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    pointer: Pointer | None = None
    final: bool = False  # True: more turns cannot help. False: it can continue (no credit, turn limit, stop).


@dataclass
class ReopenInput:
    config: AgentConfig
    pointer: Pointer
    note: str = "Continue your work. The last attempt stopped before it was finished."


@dataclass
class CollectInput:
    config: AgentConfig
    pointer: Pointer


@dataclass
class EmitInput:
    run_id: str
    event: dict[str, Any]


# ---- helpers -----------------------------------------------------------------------------------------


@contextlib.contextmanager
def keep_alive():
    """Heartbeat every few seconds, also during one long model call or one slow tool.

    A heartbeat tells the server that this attempt is alive. If none comes within the heartbeat
    timeout, the server fails the attempt and starts a retry. A crashed worker stops the ticker too,
    so a dead worker is found within the timeout. It also lets a cancel reach the activity."""
    stop = threading.Event()

    def tick() -> None:
        while not stop.wait(KEEP_ALIVE_SECONDS):
            activity.heartbeat()

    # activity.heartbeat() finds the activity through contextvars, which a new thread does not inherit.
    thread = threading.Thread(target=contextvars.copy_context().run, args=(tick,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()


@contextlib.contextmanager
def typed_errors():
    """Turn an error into an ApplicationError with a type, so Temporal's retry policy and the workflow can read it."""
    try:
        yield
    except ModelError as error:
        raise ApplicationError(str(error), type=error.kind, non_retryable=not error.retryable) from error
    except (StoreError, loop.StateError) as error:  # the same input fails again: do not retry
        raise ApplicationError(str(error), type="StateError", non_retryable=True) from error


def _result(pointer: Pointer, state: loop.AgentState, step: loop.Step) -> TurnResult:
    outcome = step.outcome
    return TurnResult(pointer, state.turns, step.action, [{**c, "turn": state.turns} for c in step.calls],
                      outcome.status if outcome else None, outcome.error if outcome else None,
                      outcome.final if outcome else False)


class Activities:
    """The activities of one worker. It holds what a worker needs: the run store and the model client."""

    def __init__(self, store: RunStore, client_factory: Callable[[], Any]):
        self.store = store
        self._client_factory = client_factory
        self._client: Any = None
        self._lock = threading.Lock()

    def client(self) -> Any:
        with self._lock:
            if self._client is None:
                self._client = self._client_factory()
            return self._client

    def _emitter(self, config: AgentConfig) -> loop.EventHandler:
        log = EventLog(self.store.events_file(config.run_id))

        def emit(kind: str, data: dict[str, Any]) -> None:  # the fixed fields come last, so data cannot override them
            log.append({**data, "agent": config.agent, "kind": kind, "t": time.time()})

        return emit

    def _run(self, config: AgentConfig, root: Any = None) -> loop._Run:
        return loop.make_run(
            get_agent(config.agent, run_tests=config.run_tests), root or self.store.workspace(config.run_id, config.agent),
            client=self.client(), model=config.model, effort=config.effort, max_tokens=config.max_tokens,
            compat=config.compat, emit=self._emitter(config), ledger=self.store.ledger(config.run_id, config.agent))

    # ---- the steps ----

    @activity.defn
    def prepare_agent(self, step: PrepareInput) -> StateRef:
        """The first state of an agent: its task, built from the request and the PRDs of the stages before it."""
        config = step.config
        with typed_errors():
            saved = self.store.latest_state(config.run_id, config.agent)
            if saved and not saved[1].ended:  # an earlier attempt of this activity already did it
                return StateRef(saved[0], saved[1].turns)
            message, _ = pipeline.agent_job(config.agent, step.request, self.store.run_dir(config.run_id))
            state = loop.AgentState.new(config.agent, message)
            return StateRef(self.store.save_state(config.run_id, config.agent, state), 0)

    @activity.defn
    def model_turn(self, step: StepInput) -> TurnResult:
        """PLAN: one model call, then the answer is put into the state."""
        config = step.config
        with typed_errors():
            state = self.store.load_state(step.pointer)
            run = self._run(config)
            attempt = activity.info().attempt
            if attempt > 1:  # the page shows that this turn started again
                run.emit("retry", {"turn": state.turns + 1, "attempt": attempt})
            with keep_alive():
                response = loop.ask_model(run, state)
            next_step = loop.record_turn(run, state, response)
            return _result(self.store.save_state(config.run_id, config.agent, state), state, next_step)

    @activity.defn
    def run_tool(self, step: ToolInput) -> ToolDone:
        """ACT and OBSERVE: one tool call. The result goes in the ledger, by call id, not in the history."""
        config = step.config
        with typed_errors(), use_workspace(self.store.workspace(config.run_id, config.agent)) as root, \
                graph.watching(root), keep_alive():
            outcome = loop.execute_call(self._run(config, root), step.call)
        return ToolDone(step.call["id"], outcome.is_error)

    @activity.defn
    def commit_tools(self, step: CommitInput) -> StateRef:
        """Put the results of the tool calls of one turn (from the ledger) into the state."""
        config = step.config
        with typed_errors():
            state = self.store.load_state(step.pointer)
            ledger = self.store.ledger(config.run_id, config.agent)
            results = []
            for call in step.calls:
                stored = ledger.get(call["id"])
                if stored is None:
                    raise StoreError(f"the result of tool call {call['id']} is not in the ledger.")
                results.append(ToolResult(stored["content"], stored["is_error"]))
            loop.commit_results(state, step.calls, results)
            return StateRef(self.store.save_state(config.run_id, config.agent, state), state.turns)

    @activity.defn
    def run_gates(self, step: StepInput) -> TurnResult:
        """The model said it is done: the checks. Either the problems go back to it, or the run ends."""
        config = step.config
        with typed_errors(), use_workspace(self.store.workspace(config.run_id, config.agent)) as root, keep_alive():
            state = self.store.load_state(step.pointer)
            next_step = loop.check_end(self._run(config, root), state)
            return _result(self.store.save_state(config.run_id, config.agent, state), state, next_step)

    @activity.defn
    def finish_agent(self, step: FinishInput) -> AgentResult:
        """The end of an agent: mark the state, keep how it ended, tell the page."""
        config = step.config
        with typed_errors():
            state = self.store.load_state(step.pointer)
            state.ended = step.final
            pointer = self.store.save_state(config.run_id, config.agent, state)
            result = AgentResult(config.agent, step.status, step.error, state.turns, len(state.written),
                                 dict(state.usage), pointer, step.final)
            emit = self._emitter(config)
            emit("done", {"status": step.status, "error": step.error, "turns": state.turns,
                          "files": len(state.written), "usage": dict(state.usage)})
            if state.final_text:
                emit("output", {"text": state.final_text[:30000]})
            if step.final:  # a final end is kept. An end that can continue (no credit, stop) is not.
                self.store.save_result(config.run_id, config.agent, pipeline.result_record(
                    SimpleNamespace(status=step.status, error=step.error, turns=state.turns, usage=state.usage,
                                    files_written=state.written)))
            return result

    @activity.defn
    def reopen_agent(self, step: ReopenInput) -> StateRef:
        """Let an ended agent continue (a person chose Retry). Its state is kept: it does not start again."""
        config = step.config
        with typed_errors():
            state = self.store.load_state(step.pointer)
            state.ended = False
            if state.messages and state.messages[-1]["role"] == "assistant":  # the model must be asked something
                state.messages.append({"role": "user", "content": step.note})
            self.store.clear_result(config.run_id, config.agent)
            return StateRef(self.store.save_state(config.run_id, config.agent, state), state.turns)

    @activity.defn
    def collect_prd(self, step: CollectInput) -> bool:
        """Keep the PRD of a finished agent for the agents after it: the files in prds/, and a new artifact version."""
        config = step.config
        with typed_errors():
            if config.agent not in pipeline.PRD_FILE:
                return False
            state = self.store.load_state(step.pointer)
            prds = self.store.prds_dir(config.run_id)
            prds.mkdir(parents=True, exist_ok=True)
            pipeline.save_prd(config.agent, SimpleNamespace(files_written=state.written, final_text=state.final_text),
                              self.store.workspace(config.run_id, config.agent), prds)
            self.store.save_artifact(config.run_id, pipeline.PRD_FILE[config.agent].removesuffix(".md"),
                                     pipeline.prd_text(config.agent, prds))
            return True

    @activity.defn
    def emit_event(self, step: EmitInput) -> None:
        """An event from a workflow (a stage change, a pause). Workflow code cannot write files, so it comes here."""
        EventLog(self.store.events_file(step.run_id)).append({**step.event, "t": time.time()})

    def all(self) -> list[Callable]:
        return [self.prepare_agent, self.model_turn, self.run_tool, self.commit_tools, self.run_gates,
                self.finish_agent, self.reopen_agent, self.collect_prd, self.emit_event]


def make_worker(client: Any, store: RunStore, client_factory: Callable[[], Any], *, task_queue: str = TASK_QUEUE,
                max_concurrent_activities: int = 32) -> Any:
    """A Temporal worker that runs the agent workflows and their activities.

    `client` is a Temporal client. `client_factory` makes the model client when the first model call needs it."""
    from temporalio.worker import Worker

    from .workflows import WORKFLOWS  # here, not at the top: workflows.py imports this file

    return Worker(client, task_queue=task_queue, workflows=WORKFLOWS, activities=Activities(store, client_factory).all(),
                  activity_executor=ThreadPoolExecutor(max_workers=max_concurrent_activities),
                  max_concurrent_activities=max_concurrent_activities)
