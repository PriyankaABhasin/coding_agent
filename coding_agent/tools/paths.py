"""Workspace path rules shared by the read and write tools.

All file access stays inside one workspace root. The root is the value of the
CODING_AGENT_ROOT environment variable, or the current directory if it is not set.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
from pathlib import Path


class ToolError(Exception):
    """A tool failure that the model can read and act on. The message goes back to the model."""


_ROOT_OVERRIDE: contextvars.ContextVar[Path | None] = contextvars.ContextVar("workspace_root", default=None)


def workspace_root() -> Path:
    override = _ROOT_OVERRIDE.get()
    if override is not None:
        return override
    return Path(os.environ.get("CODING_AGENT_ROOT") or os.getcwd()).resolve()


@contextlib.contextmanager
def use_workspace(path: str | Path):
    """Use `path` as the workspace root for all tools inside the `with` block."""
    root = Path(path).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    token = _ROOT_OVERRIDE.set(root)
    try:
        yield root
    finally:
        _ROOT_OVERRIDE.reset(token)


def is_blocked(path: Path) -> str | None:
    """Return the reason a path is blocked, or None if the path is allowed."""
    # Compare without regard to case: on a case-insensitive disk (the default on macOS and Windows), ".GIT" and ".ENV" are the same files.
    for part in path.parts:
        if part.casefold() == ".git":
            return "paths inside .git are blocked"
    name = path.name.casefold()
    if name.startswith(".env") and name != ".env.example":
        return "environment files can hold secrets and are blocked"
    return None


def resolve_in_workspace(raw_path: str, root: Path | None = None) -> Path:
    """Turn a model-supplied path into an absolute path inside the workspace.

    Raises ToolError if the path is empty, leaves the workspace (also through
    symbolic links or ".."), or is blocked.
    """
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ToolError("path is required and must be a non-empty string.")
    root = (root or workspace_root()).resolve()
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ToolError(f"path is outside the workspace root ({root}).")
    reason = is_blocked(resolved.relative_to(root))
    if reason:
        raise ToolError(f"access denied: {reason}.")
    return resolved
