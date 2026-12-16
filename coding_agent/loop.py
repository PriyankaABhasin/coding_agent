"""The agent loop: send the task to Claude, run its tool calls, repeat until it is done.

The loop is a manual tool-use loop on the Messages API. It is used for every agent.
For the coder agent, it also runs quality gates (syntax check and project rules, both
AST-based) when the model says it is done. If a gate finds problems, the problems go
back to the model, and the loop continues. This repeats at most MAX_GATE_ROUNDS times.

The loop is split into steps (docs/TEMPORAL_PLAN.md, phase 1). take_turn() does one turn and
changes one AgentState. The state holds everything the run has done and is plain data, so it
can be written to a JSON file after each turn and read back. run_agent() can start from a saved
state. This is a resume without Temporal: if a run stops (for example, no credit), run it again
from the last saved turn.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple

import anthropic

from .agents import AgentSpec
from .errors import ModelError, classify
from .tools import ToolResult, run_tool
from .tools import graph
from .tools.paths import use_workspace

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_MAX_TOKENS = 64_000  # streamed, so a large value is safe
DEFAULT_MAX_TURNS = 80
MAX_GATE_ROUNDS = 2
MAX_TOOL_RESULT_CHARS = 60_000

# Tools that change files. The loop records the paths for the report.
WRITE_TOOLS = {"write_file", "replace_symbol", "add_symbol", "delete_symbol"}

EventHandler = Callable[[str, dict[str, Any]], None]


@dataclass
class RunResult:
    status: str  # done | failed | max_turns | refused | max_tokens | api_error | stopped
    final_text: str = ""
    turns: int = 0
    files_written: list[str] = field(default_factory=list)
    gate_rounds: int = 0
    usage: dict[str, int] = field(default_factory=lambda: {
        "input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
    })
    error: str | None = None


# ---- tool input validation -----------------------------------------------------------------
# The API streams tool inputs eagerly (eager_input_streaming). It no longer checks them,
# so the loop checks each input against the tool schema before it runs the tool.

_JSON_TYPES = {
    "string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict,
}


def validate_input(schema: dict[str, Any], data: Any) -> str | None:
    if not isinstance(data, dict):
        return "input must be an object."
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in data:
            return f"missing required field '{name}'."
    if schema.get("additionalProperties") is False:
        extra = sorted(set(data) - set(properties))
        if extra:
            return f"unknown field(s): {', '.join(extra)}."
    for name, value in data.items():
        expected = properties.get(name, {}).get("type")
        if expected is None:
            continue
        python_type = _JSON_TYPES[expected]
        if isinstance(value, bool) and expected in ("integer", "number"):
            return f"field '{name}' must be {expected}."
        if not isinstance(value, python_type):
            return f"field '{name}' must be {expected}."
    return None


# ---- the loop ------------------------------------------------------------------------------


def _truncate(text: str) -> str:
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[:MAX_TOOL_RESULT_CHARS] + "\n... (result cut at the size limit)"


def _text_of(content: list[Any]) -> str:
    return "".join(b.text for b in content if getattr(b, "type", None) == "text").strip()


STATE_VERSION = 1


class StateError(ValueError):
    """A saved state cannot be used: wrong file, wrong version, or the run already ended."""


def _new_usage() -> dict[str, int]:
    return {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}


def _plain(block: Any) -> Any:
    """One message block as plain data. The API returns objects; a saved state needs dicts.

    The API accepts these dicts back as they are, so a block that was saved and loaded works
    the same as the original. Thinking blocks keep their signature."""
    if isinstance(block, dict):
        return block
    if hasattr(block, "model_dump"):  # the SDK's blocks
        return block.model_dump(exclude_none=True, mode="json")
    return {k: v for k, v in vars(block).items() if v is not None}  # any other plain object


@dataclass
class AgentState:
    """Everything one run has done so far. Plain data, so it can go to a JSON file and back.

    Save it only between turns. At that point every tool call in `messages` has its result,
    so the conversation is valid to send again. The workspace is not part of the state: a run
    continues in the same workspace, where the files it wrote are still present."""
    agent: str
    messages: list[dict[str, Any]]
    turns: int = 0  # turns that got an answer from the model
    gate_rounds: int = 0
    final_text: str = ""
    written: list[str] = field(default_factory=list)  # in the order they were first written
    called: list[str] = field(default_factory=list)  # tools that ran without an error
    usage: dict[str, int] = field(default_factory=_new_usage)
    ended: bool = False  # True when more turns cannot help (done, failed, refused). Not for no credit.

    @classmethod
    def new(cls, agent: str, user_message: str) -> "AgentState":
        return cls(agent=agent, messages=[{"role": "user", "content": user_message}])

    def to_dict(self) -> dict[str, Any]:
        messages = [{**m, "content": [_plain(b) for b in m["content"]]} if isinstance(m["content"], list) else dict(m)
                    for m in self.messages]
        return {"version": STATE_VERSION, "agent": self.agent, "messages": messages, "turns": self.turns,
                "gate_rounds": self.gate_rounds, "final_text": self.final_text, "written": list(self.written),
                "called": list(self.called), "usage": dict(self.usage), "ended": self.ended}

    @classmethod
    def from_dict(cls, data: Any) -> "AgentState":
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            raise StateError(f"this is not a saved run state of version {STATE_VERSION}.")
        try:
            return cls(agent=data["agent"], messages=list(data["messages"]), turns=data["turns"],
                       gate_rounds=data["gate_rounds"], final_text=data["final_text"], written=list(data["written"]),
                       called=list(data["called"]), usage={**_new_usage(), **data["usage"]}, ended=data["ended"])
        except (KeyError, TypeError) as error:
            raise StateError(f"the saved run state is damaged: {error!r}.") from error

    def save(self, path: str | Path) -> None:
        """Write the state to `path`. The file is complete or it is not changed: a crash during
        the write cannot damage the last good state."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(json.dumps(self.to_dict(), default=str), encoding="utf-8")
        os.replace(temporary, target)

    @classmethod
    def load(cls, path: str | Path) -> "AgentState":
        try:
            return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as error:
            raise StateError(f"cannot read the run state {path}: {error}") from error


class Outcome(NamedTuple):
    """How a run ended. `final` is False when the run can continue later (no credit, turn limit, stop)."""
    status: str
    error: str | None = None
    final: bool = False


@dataclass
class _Run:
    """What does not change while a run goes on: the agent, the client and the request settings."""
    spec: AgentSpec
    client: Any
    model: str
    max_tokens: int
    emit: EventHandler
    root: Path
    schemas: dict[str, Any]
    api_tools: list[dict[str, Any]]
    claude_only: dict[str, Any]
    ledger: Any = None  # keeps the result of each tool call by call id (store.Ledger). None: no ledger.


def make_run(spec: AgentSpec, root: Path, *, client: Any, model: str = DEFAULT_MODEL, effort: str = "high",
             max_tokens: int = DEFAULT_MAX_TOKENS, compat: bool = False, emit: EventHandler | None = None,
             ledger: Any = None) -> _Run:
    """The fixed settings of a run. `run_agent` and the Temporal activities both build their run here."""
    definitions = spec.definitions()
    # eager_input_streaming: tool inputs (file contents) stream as they are written.
    # compat=True is for models that are not Claude models: they get none of the Claude-only fields.
    api_tools = [dict(d) if compat else {**d, "eager_input_streaming": True} for d in definitions]
    claude_only = {} if compat else {
        "thinking": {"type": "adaptive"}, "output_config": {"effort": effort}, "cache_control": {"type": "ephemeral"},
    }
    return _Run(spec, client, model, max_tokens, emit or (lambda kind, data: None), root,
                {d["name"]: d["input_schema"] for d in definitions}, api_tools, claude_only, ledger)


def check_state(state: AgentState, spec: AgentSpec) -> None:
    if state.agent != spec.name:
        raise StateError(f"this state is for the '{state.agent}' agent, not '{spec.name}'.")
    if state.ended:
        raise StateError("this run already ended. There is nothing to continue.")


def run_agent(
    spec: AgentSpec,
    user_message: str,
    workspace: str | Path,
    *,
    client: Any | None = None,
    model: str = DEFAULT_MODEL,
    effort: str = "high",
    max_turns: int = DEFAULT_MAX_TURNS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    compat: bool = False,
    cancel: Any | None = None,  # a threading.Event. When it is set, the run stops before its next turn.
    on_event: EventHandler | None = None,
    state: AgentState | None = None,  # continue this saved run. `user_message` is then not used.
    on_state: Callable[[AgentState], None] | None = None,  # called after each turn, and at the end
    ledger: Any | None = None,  # a tool call that is in the ledger is not run again (store.Ledger)
) -> RunResult:
    if state is not None:
        check_state(state, spec)
    client = client or anthropic.Anthropic()
    emit = on_event or (lambda kind, data: None)
    resumed_from = state.turns if state is not None else None
    state = state or AgentState.new(spec.name, user_message)

    with use_workspace(workspace) as root, graph.watching(root):
        run = make_run(spec, root, client=client, model=model, effort=effort, max_tokens=max_tokens,
                       compat=compat, emit=emit, ledger=ledger)
        emit("start", {"agent": spec.name, "model": model, "workspace": str(root),
                       **({"resumed_from_turn": resumed_from} if resumed_from is not None else {})})
        while True:
            if state.turns >= max_turns:
                outcome = Outcome("max_turns", f"reached the limit of {max_turns} turns.")
            elif cancel is not None and cancel.is_set():
                outcome = Outcome("stopped", "stopped by the user.")
            else:
                outcome = take_turn(run, state)
            if outcome is not None:
                break
            if on_state:
                on_state(state)  # between turns: the one safe moment to save
        state.ended = outcome.final
        if on_state:
            on_state(state)
        return _finish(state, outcome, emit)


# ---- the steps of one turn -----------------------------------------------------------------
# A turn has these steps. take_turn() runs them one after another. The Temporal activities
# (durable/activities.py) run the same steps, each one alone, so each one is saved by Temporal.
#
#   ask_model      the effect: one model call. Raises a typed error (errors.py).
#   record_turn    puts the answer into the state. Says what comes next.
#   execute_call   the effect: one tool call. Its result goes in the ledger.
#   commit_results puts the tool results into the state.
#   check_end      the checks when the model says it is done.


class Step(NamedTuple):
    """What to do after a step. action: 'model' (next turn), 'tools' (run `calls`), 'check' (run the
    checks) or 'end' (the run is over, `outcome` says how). `calls` are plain dicts: id, name, input."""
    action: str
    calls: tuple[dict[str, Any], ...] = ()
    outcome: Outcome | None = None


def ask_model(run: _Run, state: AgentState) -> Any:
    """One model call. A failure is raised as a typed ModelError. `state` does not change."""
    try:
        with run.client.messages.stream(
            model=run.model,
            max_tokens=run.max_tokens,
            system=run.spec.system_prompt,
            tools=run.api_tools,
            messages=state.messages,
            **run.claude_only,
        ) as stream:
            _relay_deltas(stream, run.emit)  # the page shows the text as it is written
            return stream.get_final_message()
    except anthropic.APIError as error:
        typed = classify(error)
        raise (typed or error) from error


def record_turn(run: _Run, state: AgentState, response: Any) -> Step:
    """Put the model's answer into `state` and say what comes next."""
    emit, turn = run.emit, state.turns + 1
    state.turns = turn
    for key in state.usage:
        state.usage[key] += getattr(response.usage, key, 0) or 0
    emit("turn", {"turn": turn, "stop_reason": response.stop_reason, "usage": dict(state.usage)})

    if response.stop_reason == "refusal":
        category = getattr(getattr(response, "stop_details", None), "category", None)
        state.final_text = _text_of(response.content)
        return Step("end", outcome=Outcome("refused", f"the model declined the request (category: {category}).", final=True))

    # PLAN: what the model thought and said before it acts.
    for block in response.content:
        kind = getattr(block, "type", None)
        if kind == "thinking" and getattr(block, "thinking", ""):
            emit("think", {"turn": turn, "text": _preview(block.thinking, 1500)})
        elif kind == "text" and block.text.strip() and response.stop_reason != "end_turn":
            emit("plan", {"turn": turn, "text": _preview(block.text, 1500)})
    state.messages.append({"role": "assistant", "content": response.content})
    tool_calls = [b for b in response.content if getattr(b, "type", None) == "tool_use"]

    if response.stop_reason == "max_tokens":
        if tool_calls:  # the last call can be cut. Do not run it.
            cut = [{"type": "tool_result", "tool_use_id": c.id, "is_error": True,
                    "content": "Your output reached the length limit before this call was complete. "
                               "Do not run it again with the same size. Write smaller pieces."} for c in tool_calls]
            state.messages.append({"role": "user", "content": cut})
        else:
            state.messages.append({"role": "user", "content": "Your output reached the length limit. Continue from where you stopped."})
        return Step("model")
    if response.stop_reason == "pause_turn":
        return Step("model")
    if response.stop_reason == "tool_use":
        return Step("tools", calls=tuple({"id": c.id, "name": c.name, "input": c.input} for c in tool_calls))
    if response.stop_reason == "end_turn":
        state.final_text = _text_of(response.content)
        return Step("check")

    # any other stop reason, for example model_context_window_exceeded
    state.final_text = _text_of(response.content)
    return Step("end", outcome=Outcome("stopped", f"stopped with reason '{response.stop_reason}'.", final=True))


def execute_call(run: _Run, call: dict[str, Any]) -> ToolResult:
    """Run one tool call and put its result in the ledger. A call that is already in the ledger is
    not run again: its stored result is returned. This is what makes a repeated step safe, for
    tools that are not safe to run twice (add_symbol, delete_symbol)."""
    if run.ledger is not None:
        stored = run.ledger.get(call["id"])
        if stored is not None:
            return ToolResult(stored["content"], stored["is_error"])
    emit = run.emit
    emit("act", {"turn": call.get("turn"), "name": call["name"], "input": _summary(call["input"])})  # ACT
    started = time.monotonic()
    outcome = _execute(run, call["name"], call["input"])
    emit("observe", {"turn": call.get("turn"), "name": call["name"], "is_error": outcome.is_error,  # OBSERVE
                     "ms": int((time.monotonic() - started) * 1000), "text": _preview(outcome.content, 700)})
    emit("tool", {"name": call["name"], "input": _summary(call["input"]), "is_error": outcome.is_error})
    if run.ledger is not None:
        run.ledger.put(call["id"], {"content": outcome.content, "is_error": outcome.is_error})
    return outcome


def commit_results(state: AgentState, calls: Any, results: list[ToolResult]) -> None:
    """Put the results of the tool calls of one turn into `state`: the message, the files written, the tools used."""
    blocks = []
    for call, outcome in zip(calls, results):
        if call["name"] in WRITE_TOOLS and not outcome.is_error:
            path = (call["input"] or {}).get("path")
            if isinstance(path, str) and path not in state.written:
                state.written.append(path)
        if not outcome.is_error and call["name"] not in state.called:
            state.called.append(call["name"])
        block: dict[str, Any] = {"type": "tool_result", "tool_use_id": call["id"], "content": _truncate(outcome.content)}
        if outcome.is_error:
            block["is_error"] = True
        blocks.append(block)
    state.messages.append({"role": "user", "content": blocks})


def check_end(run: _Run, state: AgentState) -> Step:
    """The model says it is done. Check the required tools and the gates. Either send the problems
    back to the model (Step 'model'), or end the run."""
    problems: list[str] = []
    missing = [t for t in run.spec.required_tools if t not in state.called]
    if missing:
        problems.append("You did not use the required tool(s): " + ", ".join(missing)
                        + ". Use them now, as your instructions say. Then give your final message again.")
    if state.gate_rounds < MAX_GATE_ROUNDS:
        for gate in run.spec.gates:
            problems += gate(run.root)
    if missing and state.gate_rounds >= MAX_GATE_ROUNDS:
        return Step("end", outcome=Outcome("failed", "the agent did not use the required tool(s): " + ", ".join(missing), final=True))
    if problems:
        state.gate_rounds += 1
        run.emit("gate", {"round": state.gate_rounds, "problems": problems})
        state.messages.append({"role": "user", "content": (
            "The automatic checks found problems. Fix each one. Then give your final message again.\n\n"
            + "\n\n".join(problems))})
        return Step("model")
    if run.spec.report_file and state.final_text:
        (run.root / run.spec.report_file).write_text(state.final_text + "\n", encoding="utf-8")
        if run.spec.report_file not in state.written:
            state.written.append(run.spec.report_file)
    return Step("end", outcome=Outcome("done", None, final=True))


def _execute(run: _Run, name: str, tool_input: Any) -> ToolResult:
    if name not in run.schemas:
        return ToolResult(f"Unknown tool: {name}. Your tools: {', '.join(run.schemas)}.", is_error=True)
    problem = validate_input(run.schemas[name], tool_input)
    if problem:
        return ToolResult(f"Invalid input for {name}: {problem}", is_error=True)
    if name in run.spec.extra_tools:
        try:
            return ToolResult(run.spec.extra_tools[name][1](**tool_input))
        except Exception as error:  # a tool failure goes back to the model
            return ToolResult(str(error), is_error=True)
    return run_tool(name, tool_input)


def take_turn(run: _Run, state: AgentState) -> Outcome | None:
    """One turn: ask the model, then act on its answer. Changes `state`.

    Returns None when the run goes on, or the Outcome when it is over. A turn that fails with an
    API error changes nothing in `state`, so the same turn can be tried again later."""
    try:
        response = ask_model(run, state)
    except ModelError as error:
        return Outcome("api_error", str(error))
    step = record_turn(run, state, response)
    if step.action == "tools":
        calls = [{**c, "turn": state.turns} for c in step.calls]
        commit_results(state, calls, [execute_call(run, c) for c in calls])
        return None
    if step.action == "check":
        step = check_end(run, state)
    return step.outcome if step.action == "end" else None


def _relay_deltas(stream: Any, emit: EventHandler) -> None:
    """Send the text and the thinking of the model as they stream, in pieces of at most about 0.25 seconds."""
    if not hasattr(stream, "__iter__"):
        return
    pending: dict[str, list[str]] = {"text": [], "thinking": []}
    last = time.monotonic()

    def flush() -> None:
        for kind, parts in pending.items():
            if parts:
                emit("delta", {"channel": kind, "text": "".join(parts)})
                parts.clear()

    for event in stream:
        kind = getattr(event, "type", None)
        if kind == "text":
            pending["text"].append(event.text)
        elif kind == "thinking":
            pending["thinking"].append(event.thinking)
        else:
            continue
        if time.monotonic() - last >= 0.25:
            flush()
            last = time.monotonic()
    flush()


def _preview(text: str, limit: int) -> str:
    text = text if isinstance(text, str) else str(text)
    return text if len(text) <= limit else text[:limit].rstrip() + f" ... ({len(text) - limit} more characters)"


def _summary(tool_input: Any) -> dict[str, Any]:
    """A short form of a tool input for logs. File contents are not logged."""
    if not isinstance(tool_input, dict):
        return {}
    short: dict[str, Any] = {}
    for key, value in tool_input.items():
        short[key] = value if isinstance(value, (int, float, bool)) or (isinstance(value, str) and len(value) <= 80) else f"<{type(value).__name__} {len(value)}>"
    return short


def _finish(state: AgentState, outcome: Outcome, emit: EventHandler) -> RunResult:
    result = RunResult(status=outcome.status, final_text=state.final_text, turns=state.turns,
                       files_written=list(state.written), gate_rounds=state.gate_rounds,
                       usage=dict(state.usage), error=outcome.error)
    emit("done", {"status": outcome.status, "error": outcome.error, "turns": result.turns,
                  "files": len(result.files_written), "usage": dict(result.usage)})
    return result


def jsonl_logger(path: str | Path) -> EventHandler:
    """An event handler that writes each event as one JSON line."""
    log = Path(path)
    log.parent.mkdir(parents=True, exist_ok=True)

    def handler(kind: str, data: dict[str, Any]) -> None:
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": time.time(), "event": kind, **data}, default=str) + "\n")

    return handler
