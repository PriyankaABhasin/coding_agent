"""Tool plumbing: a Tool is a name + description + JSON schema + a function.

The schema/description is what the model sees; `run` is what we execute. There is
deliberately no agent loop here: a harness will later call `registry.execute`.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class ToolError(Exception):
    """Expected, model-actionable failure (bad path, file too big...). The message
    is returned to the model as an error result so it can correct itself."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    run: Callable[..., str]

    def spec(self) -> dict:
        # strict + additionalProperties:false => inputs always match the schema.
        return {"name": self.name, "description": self.description,
                "input_schema": self.input_schema, "strict": True}


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


class Workspace:
    """Directory the file tools are confined to (including via symlinks)."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, path: str) -> Path:
        if not path or "\x00" in path:
            raise ToolError("path must be a non-empty string")
        target = (self.root / path).resolve()  # absolute `path` replaces root, then is rejected below
        if target != self.root and self.root not in target.parents:
            raise ToolError(f"path '{path}' is outside the workspace")
        return target

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()
