"""read tool: return a text file from the workspace, with line numbers."""
from __future__ import annotations

from tools.base import Tool, ToolError, Workspace

MAX_BYTES = 1_000_000
DEFAULT_LIMIT = 2000

DESCRIPTION = """Read a text file from the workspace and return its contents with line numbers (format: `<line>\\t<text>`).

Use it to look at existing documents (PRDs, notes, specs, code) before editing or referring to them, and to check a file you wrote. Always read a file before you overwrite it with `write`.
- `path` is relative to the workspace root; paths outside it are rejected.
- Long files are returned in pages of up to 2000 lines. Use `offset` (1-based first line) and `limit` to read further; the reply says when more lines remain.
- Fails for missing files, directories, binary files, and files over 1 MB. It does not list directories or search file contents."""


def make_read(ws: Workspace) -> Tool:
    def run(path: str, offset: int = 1, limit: int = DEFAULT_LIMIT) -> str:
        p = ws.resolve(path)
        if not p.exists():
            raise ToolError(f"file not found: {path}")
        if p.is_dir():
            raise ToolError(f"'{path}' is a directory, not a file")
        if p.stat().st_size > MAX_BYTES:
            raise ToolError(f"'{path}' is larger than {MAX_BYTES} bytes; it is too large to read")
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ToolError(f"'{path}' is not a UTF-8 text file")
        if offset < 1 or limit < 1:
            raise ToolError("offset and limit must be >= 1")
        lines = text.splitlines()
        if not lines:
            return f"({path} is empty)"
        if offset > len(lines):
            raise ToolError(f"offset {offset} is past the end of the file ({len(lines)} lines)")
        chunk = lines[offset - 1: offset - 1 + limit]
        out = "\n".join(f"{i}\t{l}" for i, l in enumerate(chunk, offset))
        end = offset + len(chunk) - 1
        if end < len(lines):
            out += f"\n[showing lines {offset}-{end} of {len(lines)}; call again with offset={end + 1} for more]"
        return out

    return Tool(
        "read", DESCRIPTION,
        {"type": "object", "additionalProperties": False, "required": ["path"], "properties": {
            "path": {"type": "string", "description": "File path relative to the workspace root."},
            "offset": {"type": "integer", "description": "1-based line to start from (default 1)."},
            "limit": {"type": "integer", "description": "Max lines to return (default 2000)."}}},
        run)
