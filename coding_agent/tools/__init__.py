"""Tools for the agents: read_file, write_file, web_search.

TOOL_DEFINITIONS goes in the `tools` parameter of a Claude API request.
run_tool(name, input) runs one tool call and returns the fields of a tool_result block.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from . import ast_tools, graph
from .definitions import READ_FILE, TOOL_BY_NAME, TOOL_DEFINITIONS, WEB_SEARCH, WRITE_FILE
from .paths import ToolError
from .read import read_file
from .web_search import web_search
from .write import write_file

TOOLS: dict[str, Callable[..., str]] = {
    "read_file": read_file,
    "write_file": write_file,
    "web_search": web_search,
    "list_symbols": ast_tools.list_symbols,
    "read_symbol": ast_tools.read_symbol,
    "replace_symbol": ast_tools.replace_symbol,
    "add_symbol": ast_tools.add_symbol,
    "delete_symbol": ast_tools.delete_symbol,
    "check_syntax": ast_tools.check_syntax,
    "check_constraints": ast_tools.check_constraints,
    "graph_build": graph.graph_build,
    "graph_find": graph.graph_find,
    "graph_ask": graph.graph_ask,
    "run_tests": ast_tools.run_tests,
}


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


def run_tool(name: str, tool_input: dict[str, Any]) -> ToolResult:
    """Run one tool call. A failure becomes an error result. It never raises to the caller."""
    function = TOOLS.get(name)
    if function is None:
        return ToolResult(f"Unknown tool: {name}. Known tools: {', '.join(TOOLS)}.", is_error=True)
    if not isinstance(tool_input, dict):
        return ToolResult("Tool input must be an object.", is_error=True)
    try:
        return ToolResult(function(**tool_input))
    except ToolError as error:
        return ToolResult(str(error), is_error=True)
    except TypeError as error:  # wrong or missing argument names
        return ToolResult(f"Invalid tool input: {error}", is_error=True)
    except OSError as error:
        return ToolResult(f"File system error: {error.strerror or error}", is_error=True)


__all__ = [
    "READ_FILE",
    "TOOLS",
    "TOOL_BY_NAME",
    "TOOL_DEFINITIONS",
    "ToolError",
    "ToolResult",
    "WEB_SEARCH",
    "WRITE_FILE",
    "read_file",
    "run_tool",
    "web_search",
    "write_file",
]
