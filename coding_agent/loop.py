"""The agent loop: send the task to Claude, run its tool calls, repeat until it is done.

The loop is a manual tool-use loop on the Messages API. It is used for every agent.
For the coder agent, it also runs quality gates (syntax check and project rules, both
AST-based) when the model says it is done. If a gate finds problems, the problems go
back to the model, and the loop continues. This repeats at most MAX_GATE_ROUNDS times.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import anthropic

from .agents import AgentSpec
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
) -> RunResult:
    client = client or anthropic.Anthropic()
    emit = on_event or (lambda kind, data: None)
    result = RunResult(status="stopped")

    definitions = spec.definitions()
    schemas = {d["name"]: d["input_schema"] for d in definitions}
    # eager_input_streaming: tool inputs (file contents) stream as they are written.
    # compat=True is for models that are not Claude models: they get none of the Claude-only fields.
    api_tools = [dict(d) if compat else {**d, "eager_input_streaming": True} for d in definitions]
    claude_only = {} if compat else {
        "thinking": {"type": "adaptive"}, "output_config": {"effort": effort}, "cache_control": {"type": "ephemeral"},
    }
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    written: dict[str, None] = {}  # ordered set
    called: set[str] = set()  # tools that ran without an error

    def execute(name: str, tool_input: Any) -> ToolResult:
        if name not in schemas:
            return ToolResult(f"Unknown tool: {name}. Your tools: {', '.join(schemas)}.", is_error=True)
        problem = validate_input(schemas[name], tool_input)
        if problem:
            return ToolResult(f"Invalid input for {name}: {problem}", is_error=True)
        if name in spec.extra_tools:
            try:
                return ToolResult(spec.extra_tools[name][1](**tool_input))
            except Exception as error:  # a tool failure goes back to the model
                return ToolResult(str(error), is_error=True)
        return run_tool(name, tool_input)

    with use_workspace(workspace) as root, graph.watching(root):
        emit("start", {"agent": spec.name, "model": model, "workspace": str(root)})
        for turn in range(1, max_turns + 1):
            if cancel is not None and cancel.is_set():
                return _finish(result, written, "stopped", "stopped by the user.", emit)
            result.turns = turn
            try:
                with client.messages.stream(
                    model=model,
                    max_tokens=max_tokens,
                    system=spec.system_prompt,
                    tools=api_tools,
                    messages=messages,
                    **claude_only,
                ) as stream:
                    _relay_deltas(stream, emit)  # the page shows the text as it is written
                    response = stream.get_final_message()
            except anthropic.RateLimitError:
                return _finish(result, written, "api_error", "rate limited. Wait and run again.", emit)
            except anthropic.APIConnectionError:
                return _finish(result, written, "api_error", "could not reach the API.", emit)
            except anthropic.APIStatusError as error:
                return _finish(result, written, "api_error", f"API error, HTTP status {error.status_code}: {error.message}", emit)

            for key in result.usage:
                result.usage[key] += getattr(response.usage, key, 0) or 0
            emit("turn", {"turn": turn, "stop_reason": response.stop_reason, "usage": dict(result.usage)})

            if response.stop_reason == "refusal":
                category = getattr(getattr(response, "stop_details", None), "category", None)
                result.final_text = _text_of(response.content)
                return _finish(result, written, "refused", f"the model declined the request (category: {category}).", emit)

            # PLAN: what the model thought and said before it acts.
            for block in response.content:
                kind = getattr(block, "type", None)
                if kind == "thinking" and getattr(block, "thinking", ""):
                    emit("think", {"turn": turn, "text": _preview(block.thinking, 1500)})
                elif kind == "text" and block.text.strip() and response.stop_reason != "end_turn":
                    emit("plan", {"turn": turn, "text": _preview(block.text, 1500)})
            messages.append({"role": "assistant", "content": response.content})
            tool_calls = [b for b in response.content if getattr(b, "type", None) == "tool_use"]

            if response.stop_reason == "max_tokens":
                if tool_calls:  # the last call can be cut. Do not run it.
                    cut = [{"type": "tool_result", "tool_use_id": c.id, "is_error": True,
                            "content": "Your output reached the length limit before this call was complete. "
                                       "Do not run it again with the same size. Write smaller pieces."} for c in tool_calls]
                    messages.append({"role": "user", "content": cut})
                else:
                    messages.append({"role": "user", "content": "Your output reached the length limit. Continue from where you stopped."})
                continue

            if response.stop_reason == "pause_turn":
                continue

            if response.stop_reason == "tool_use":
                results = []
                for call in tool_calls:
                    emit("act", {"turn": turn, "name": call.name, "input": _summary(call.input)})  # ACT
                    started = time.monotonic()
                    outcome = execute(call.name, call.input)
                    emit("observe", {"turn": turn, "name": call.name, "is_error": outcome.is_error,  # OBSERVE
                                     "ms": int((time.monotonic() - started) * 1000), "text": _preview(outcome.content, 700)})
                    if call.name in WRITE_TOOLS and not outcome.is_error:
                        path = (call.input or {}).get("path")
                        if isinstance(path, str):
                            written.setdefault(path)
                    if not outcome.is_error:
                        called.add(call.name)
                    emit("tool", {"name": call.name, "input": _summary(call.input), "is_error": outcome.is_error})
                    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.id, "content": _truncate(outcome.content)}
                    if outcome.is_error:
                        block["is_error"] = True
                    results.append(block)
                messages.append({"role": "user", "content": results})
                continue

            if response.stop_reason == "end_turn":
                result.final_text = _text_of(response.content)
                problems: list[str] = []
                missing = [t for t in spec.required_tools if t not in called]
                if missing:
                    problems.append("You did not use the required tool(s): " + ", ".join(missing)
                                    + ". Use them now, as your instructions say. Then give your final message again.")
                if result.gate_rounds < MAX_GATE_ROUNDS:
                    for gate in spec.gates:
                        problems += gate(root)
                if missing and result.gate_rounds >= MAX_GATE_ROUNDS:
                    return _finish(result, written, "failed", "the agent did not use the required tool(s): " + ", ".join(missing), emit)
                if problems:
                    result.gate_rounds += 1
                    emit("gate", {"round": result.gate_rounds, "problems": problems})
                    messages.append({"role": "user", "content": (
                        "The automatic checks found problems. Fix each one. Then give your final message again.\n\n"
                        + "\n\n".join(problems))})
                    continue
                if spec.report_file and result.final_text:
                    (root / spec.report_file).write_text(result.final_text + "\n", encoding="utf-8")
                    written.setdefault(spec.report_file)
                return _finish(result, written, "done", None, emit)

            # any other stop reason, for example model_context_window_exceeded
            result.final_text = _text_of(response.content)
            return _finish(result, written, "stopped", f"stopped with reason '{response.stop_reason}'.", emit)

        return _finish(result, written, "max_turns", f"reached the limit of {max_turns} turns.", emit)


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


def _finish(result: RunResult, written: dict[str, None], status: str, error: str | None, emit: EventHandler) -> RunResult:
    result.status = status
    result.error = error
    result.files_written = list(written)
    emit("done", {"status": status, "error": error, "turns": result.turns, "files": len(result.files_written), "usage": dict(result.usage)})
    return result


def jsonl_logger(path: str | Path) -> EventHandler:
    """An event handler that writes each event as one JSON line."""
    log = Path(path)
    log.parent.mkdir(parents=True, exist_ok=True)

    def handler(kind: str, data: dict[str, Any]) -> None:
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": time.time(), "event": kind, **data}, default=str) + "\n")

    return handler
