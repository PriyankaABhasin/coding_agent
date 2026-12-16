"""find tool: locate and understand code, docs and their relations through the repo's knowledge graph."""
from __future__ import annotations

from codegraph import CodeGraph, GraphError
from tools.base import Tool, ToolError

ACTIONS = ["query", "explain", "path", "callers", "callees", "affected", "outline"]

DESCRIPTION = """Find things in the workspace using its knowledge graph (symbols, files, docs and how they connect). Use it INSTEAD of guessing file locations, and before changing existing code. It is rebuilt automatically when files change, so it also sees files written moments ago.

Actions (`target` is the question, symbol or file; `to` is only for `path`):
- `query`: plain-language question, e.g. "how are PRDs turned into code". Returns the most relevant nodes with file and line and their relations. Start here when you do not know the names.
- `explain`: one symbol or file: where it is defined, what it connects to, and how (calls, imports, inherits, uses).
- `callers`: every call site of a function/method. Run before changing a signature or behaviour. `callees` lists what a function calls.
- `affected`: everything that could be impacted if this symbol changes.
- `path`: how two named things connect (`target` -> `to`).
- `outline`: the symbols of one file with line numbers; `target` is a file path.
Relations are tagged EXTRACTED (read directly from the source) or INFERRED (resolved by the tool): treat INFERRED ones as hints and verify with `read`. Names may be `Class.method` or `file.py:name`. It finds structure, not file contents: use `read` to see the code, and `web_search` for anything outside the workspace."""


def make_find(graph: CodeGraph) -> Tool:
    def run(action: str, target: str, to: str | None = None, budget: int = 2000) -> str:
        try:
            if action == "query":
                return graph.query(target, budget=budget)
            if action == "path":
                if not to:
                    raise ToolError("`path` needs both `target` and `to`")
                return graph.path(target, to)
            if action in ACTIONS:
                return getattr(graph, action)(target)
            raise ToolError(f"unknown action '{action}'; use one of {', '.join(ACTIONS)}")
        except GraphError as e:
            raise ToolError(str(e)) from None

    return Tool(
        "find", DESCRIPTION,
        {"type": "object", "additionalProperties": False, "required": ["action", "target"], "properties": {
            "action": {"type": "string", "enum": ACTIONS, "description": "What to look up."},
            "target": {"type": "string", "description": "Question, symbol name or file path."},
            "to": {"type": "string", "description": "Second node, for `path` only."},
            "budget": {"type": "integer", "description": "Max tokens of output for `query` (default 2000, max 8000)."}}},
        run)
