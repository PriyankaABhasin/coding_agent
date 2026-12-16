"""Tool registry. A future harness needs only `specs()` (for the model) and `execute()`."""
from __future__ import annotations

from typing import Any

from tools.base import Tool, ToolError, ToolResult, Workspace
from codegraph import CodeGraph
from tools.find import make_find
from tools.read import make_read
from tools.web_search import make_web_search
from tools.write import make_write


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {t.name: t for t in tools}

    def specs(self) -> list[dict]:
        return [t.spec() for t in self._tools.values()]

    def execute(self, name: str, tool_input: dict) -> ToolResult:
        """Never raises: every failure becomes an error result the model can read."""
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(f"unknown tool '{name}'; available: {', '.join(self._tools)}", True)
        try:
            return ToolResult(tool.run(**tool_input))
        except ToolError as e:
            return ToolResult(str(e), True)
        except TypeError as e:  # wrong/missing arguments
            return ToolResult(f"invalid arguments for {name}: {e}", True)
        except OSError as e:
            return ToolResult(f"{name} failed: {e.strerror or e}", True)
        except Exception as e:  # e.g. network/API errors in web_search
            return ToolResult(f"{name} failed: {type(e).__name__}: {e}", True)


def default_registry(workspace: str, search_client: Any = None, graph: CodeGraph | None = None) -> ToolRegistry:
    ws = Workspace(workspace)
    return ToolRegistry([make_find(graph or CodeGraph(ws.root)), make_read(ws), make_write(ws),
                         make_web_search(search_client)])
