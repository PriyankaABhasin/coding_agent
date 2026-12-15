"""Backend agent: turns an ArchitectureSpec into backend source files.

Generated output is checked (syntax, path safety) before touching disk, and
problems are fed back to the model for repair.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path, PurePosixPath

from agents.architect import ArchitectureSpec
from base import Agent

ORM_MARKERS = ("sqlalchemy", "django.db", "peewee", "tortoise", "sqlmodel", "prisma", "typeorm", "sequelize")

SYSTEM = """You are a senior backend engineer. Implement the backend described by the
architecture spec you are given.

Rules:
- Implement every endpoint exactly as specified (method, path, status codes, error cases).
- Layering: routes (HTTP only) -> services (business logic) -> repositories (data access).
  Repositories are the ONLY place that touch the database and must be small functions/classes
  with parameterised queries. NO ORM; use the stdlib driver (sqlite3) or a plain driver with raw SQL.
  Another agent owns the final schema, so keep SQL in clearly named repository modules.
- Validate all input; never build SQL by string concatenation; never log secrets.
- Config via environment variables. Include requirements.txt and a short README.md.
- Do not write tests or frontend code.

Reply with ONE JSON object only: {"files": [{"path": "relative/posix/path", "content": "..."}]}.
Paths must be relative, inside the project, no '..'."""


class BackendAgent(Agent):
    name = "backend"
    system_prompt = SYSTEM

    def parse(self, data: dict) -> dict[str, str]:
        files = data["files"]
        if not isinstance(files, list) or not files:
            raise ValueError("'files' must be a non-empty list")
        out: dict[str, str] = {}
        for f in files:
            path, content = f["path"], f["content"]
            p = PurePosixPath(path)
            if p.is_absolute() or ".." in p.parts or not p.parts or "\\" in path:
                raise ValueError(f"unsafe path '{path}'")
            if path in out:
                raise ValueError(f"duplicate path '{path}'")
            if not isinstance(content, str):
                raise ValueError(f"{path}: content must be a string")
            self._check(path, content)
            out[path] = content
        return out

    @staticmethod
    def _check(path: str, content: str) -> None:
        if path.endswith(".py"):
            try:
                ast.parse(content)
            except SyntaxError as e:
                raise ValueError(f"{path}: syntax error line {e.lineno}: {e.msg}")
            low = content.lower()
            for marker in ORM_MARKERS:
                if marker in low:
                    raise ValueError(f"{path}: ORM usage ('{marker}') is not allowed; use raw SQL")
        elif path.endswith(".json"):
            try:
                json.loads(content)
            except json.JSONDecodeError as e:
                raise ValueError(f"{path}: invalid JSON: {e}")

    def build(self, spec: ArchitectureSpec, out_dir: str | Path) -> list[str]:
        files = self.ask(f"Architecture spec (JSON):\n{spec.to_json()}")
        root = Path(out_dir).resolve()
        for rel, content in files.items():
            target = (root / rel).resolve()
            if root not in target.parents:  # belt and braces after parse()
                raise ValueError(f"unsafe path '{rel}'")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        return sorted(files)
