"""Chapter 1, Topic 7: the invoker. Turns a model's tool call into a result, and never raises.

The model sends a tool name and a dict of arguments. We check them against the
tool's input schema, run the tool, and ALWAYS answer with the same envelope:

  {"ok": true,  "data": {...}}      the shape each tool's `output` describes
  {"ok": false, "error": "..."}     unknown tool, bad arguments, or a tool failure

A fixed envelope means the loop never needs to guess whether a call worked, and
an error message goes back to the model so it can correct itself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reviewer.tool_specs import SPECS, ToolSpec
from reviewer.toolset import ToolError

# JSON Schema type name -> Python type. bool is excluded from numbers below.
TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list}


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: str | None = None

    def to_json(self) -> str:
        return json.dumps({"ok": True, "data": self.data} if self.ok else {"ok": False, "error": self.error})


def check_args(spec: ToolSpec, args: Any) -> str | None:
    """None if `args` fit the tool's input schema, else a message naming every problem."""
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    schema, problems = spec.input_schema, []
    problems += [f"missing required argument {k!r}" for k in schema["required"] if k not in args]
    for key, value in args.items():
        prop = schema["properties"].get(key)
        if prop is None:
            problems.append(f"unknown argument {key!r}")
            continue
        want = TYPES[prop["type"]]
        # In Python bool is an int; "true" must not pass as a line number.
        if not isinstance(value, want) or (isinstance(value, bool) and prop["type"] != "boolean"):
            problems.append(f"argument {key!r} must be {prop['type']}")
        elif prop["type"] == "array" and not all(isinstance(x, str) for x in value):
            problems.append(f"argument {key!r} must be a list of strings")
    return "; ".join(problems) or None


def invoke(root: Path, name: str, args: Any) -> ToolResult:
    """Run tool `name` with `args` inside `root`. Every failure becomes ok=False."""
    spec = SPECS.get(name)
    if spec is None:
        return ToolResult(False, error=f"unknown tool {name!r}; available: {', '.join(SPECS)}")
    problem = check_args(spec, args)
    if problem:
        return ToolResult(False, error=f"bad arguments for {name}: {problem}")
    try:
        return ToolResult(True, data=spec.run(root, args))
    except ToolError as exc:
        return ToolResult(False, error=str(exc))
    except OSError as exc:  # e.g. permission denied, path is a directory
        return ToolResult(False, error=f"{type(exc).__name__}: {exc}")


def invoke_json(root: Path, name: str, raw_args: str | dict | None) -> str:
    """Same, for providers that send arguments as a JSON string (OpenAI/OpenRouter). Returns the envelope as JSON."""
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (raw_args or {})
    except json.JSONDecodeError:
        return ToolResult(False, error="arguments were not valid JSON").to_json()
    return invoke(root, name, args).to_json()
