"""write tool: create or overwrite a UTF-8 text file in the workspace."""
from __future__ import annotations

import os
import tempfile

from tools.base import Tool, ToolError, Workspace

MAX_BYTES = 1_000_000

DESCRIPTION = """Write a complete text file to the workspace, creating parent directories as needed.

Use it to save deliverables such as a PRD (e.g. `prd/checkout.md`), supporting notes, or JSON data. The content you pass is the ENTIRE file: an existing file at that path is replaced, so `read` it first if you need to keep any of it.
- `path` is relative to the workspace root; paths outside it are rejected.
- Set `overwrite` to false to fail instead of replacing an existing file.
- Text only (UTF-8), up to 1 MB. It does not append or patch; to change part of a file, read it and write the whole updated file."""


def make_write(ws: Workspace) -> Tool:
    def run(path: str, content: str, overwrite: bool = True) -> str:
        p = ws.resolve(path)
        if p == ws.root or p.is_dir():
            raise ToolError(f"'{path}' is a directory")
        if len(content.encode("utf-8")) > MAX_BYTES:
            raise ToolError(f"content exceeds {MAX_BYTES} bytes")
        existed = p.exists()
        if existed and not overwrite:
            raise ToolError(f"'{path}' already exists and overwrite is false")
        p.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file then rename, so a crash never leaves a half-written file.
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".write-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            os.replace(tmp, p)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        n = len(content.encode("utf-8"))
        return f"{'Overwrote' if existed else 'Created'} {ws.rel(p)} ({n} bytes, {content.count(chr(10)) + 1} lines)"

    return Tool(
        "write", DESCRIPTION,
        {"type": "object", "additionalProperties": False, "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "File path relative to the workspace root."},
            "content": {"type": "string", "description": "Full file contents."},
            "overwrite": {"type": "boolean", "description": "Replace an existing file (default true)."}}},
        run)
