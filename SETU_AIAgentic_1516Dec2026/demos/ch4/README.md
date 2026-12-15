# Chapter 4 demos

No API key needed; every demo runs offline. The servers start as child
processes over stdio.

| Demo | Topic | Shows |
|------|-------|-------|
| `python -m demos.ch4.d01_hello_mcp` | 36 | The protocol lifecycle frame by frame: initialize, initialized, tools/list, tools/call, and a useful miss. |
| `python -m demos.ch4.d02_allow_list` | 38 | `repo_server` offers a write tool; the allow-list keeps it out of the registry, the hook blocks a forced call, and the Registry refuses it even if allowed. |
| `python -m demos.ch4.d03_tool_poisoning` | 38 | A tool approved with a benign description is refused after its description gains a hidden instruction. |
| [d04_inspector.md](d04_inspector.md) | 42 | MCP Inspector commands for each server, and what to check. |
