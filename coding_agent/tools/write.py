"""write_file tool: create or replace a text file inside the workspace."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .paths import ToolError, resolve_in_workspace, workspace_root

MAX_CONTENT_BYTES = 1024 * 1024  # refuse content larger than 1 MB


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Write `data` to `target` through a temporary file and a rename.

    A failure in the middle never leaves a half-written file. Parent directories
    are created. The mode of an existing file is kept.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".write-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if target.exists():
            os.chmod(temp_name, target.stat().st_mode & 0o777)
        os.replace(temp_name, target)
    except BaseException:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise


def write_file(path: str, content: str, overwrite: bool = False) -> str:
    if not isinstance(content, str):
        raise ToolError("content must be a string.")
    data = content.encode("utf-8")
    if len(data) > MAX_CONTENT_BYTES:
        raise ToolError(f"content is {len(data)} bytes. The limit is {MAX_CONTENT_BYTES} bytes.")

    root = workspace_root()
    target = resolve_in_workspace(path, root)
    shown = target.relative_to(root)
    if "graphify-out" in shown.parts:
        raise ToolError("graphify-out holds the knowledge graph. The graph tools write it. Do not write there.")

    if target.is_dir():
        raise ToolError(f"{shown} is a directory.")
    existed = target.exists()
    if existed and not overwrite:
        raise ToolError(
            f"{shown} already exists. Read it first. Then call write_file again with overwrite=true."
        )

    atomic_write_bytes(target, data)

    lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    verb = "Overwrote" if existed else "Created"
    return f"{verb} {shown} ({len(data)} bytes, {lines} lines)."
