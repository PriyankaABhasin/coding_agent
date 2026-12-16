"""Backend agent: turns an ArchitectureSpec into backend source files.

Generated output is checked (syntax, path safety) before touching disk, and
problems are fed back to the model for repair.
"""
from __future__ import annotations

import ast
import json
import re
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
- Use the architecture spec's endpoints at EXACTLY the given methods and paths (a verifier checks this), with no extra path prefix.
- requirements.txt must list every third-party package the code imports, with `>=` minimum versions and NO exact pins, including
  extras you rely on (e.g. `pydantic[email]` when using EmailStr). Use only documented APIs of your libraries: do not invent
  keyword arguments (FastAPI's HTTPException has no `code` argument: define your own error class if you need one).
- Never read a row back through a different database connection before the transaction that wrote it has committed.
- Do not write tests or frontend code.

Reply with ONE JSON object only:
{"files": [{"path": "relative/posix/path", "content": "..."}],
 "run": {"entrypoint": "app.main:app", "env": {"VAR": "value needed to boot"}, "headers": {"X-API-Key": "value for the same secret"}}}
`run` tells the verifier how to start the app: the ASGI `module:attr`, the environment variables it needs to boot (use throwaway
test values for secrets) and any auth headers its protected endpoints expect (matching those values).
Paths must be relative, inside the project, no '..'."""

REPAIR = """Your backend was started and tested for real, and it failed. Fix the ROOT CAUSES of the failures below.
Reply with the same JSON object, containing ONLY the files you change (each with its complete new content), and `run` only if it
must change. Do not rewrite unrelated files. Every failure must be addressed, and your fix must not break the spec's endpoints."""


SKIP_DIRS = {".venv", "venv", "__pycache__", "node_modules", ".git", "data"}
MAX_PROJECT_CHARS = 250_000


def read_project(root: Path) -> dict[str, str]:
    """All text files of a generated project (for repair prompts)."""
    out, total = {}, 0
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if not f.is_file() or set(rel.parts[:-1]) & SKIP_DIRS or f.suffix in {".db", ".pyc", ".sqlite"}:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        total += len(text)
        if total > MAX_PROJECT_CHARS:
            raise ValueError(f"project is larger than {MAX_PROJECT_CHARS} characters; too big to repair in one prompt")
        out[rel.as_posix()] = text
    return out


class BackendAgent(Agent):
    name = "backend"
    system_prompt = SYSTEM
    run_info: dict | None = None  # how to start the generated app, as declared by the model

    def parse(self, data: dict) -> dict[str, str]:
        run = data.get("run")
        if run is not None:
            ep = run.get("entrypoint", "") if isinstance(run, dict) else None
            if not isinstance(run, dict) or (ep and not re.fullmatch(r"[\w.]+:\w+", ep)):
                raise ValueError("'run' must be an object whose entrypoint looks like 'app.main:app'")
            for k in ("env", "headers"):
                if not all(isinstance(a, str) and isinstance(b, str) for a, b in run.get(k, {}).items()):
                    raise ValueError(f"run.{k} must map strings to strings")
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
        if run is not None:
            self.run_info = {**(self.run_info or {}), **run}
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

    @staticmethod
    def _write(files: dict[str, str], out_dir: str | Path) -> list[str]:
        root = Path(out_dir).resolve()
        for rel, content in files.items():
            target = (root / rel).resolve()
            if root not in target.parents:  # belt and braces after parse()
                raise ValueError(f"unsafe path '{rel}'")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        return sorted(files)

    def build(self, spec: ArchitectureSpec, out_dir: str | Path) -> list[str]:
        self.run_info = None
        return self._write(self.ask(f"Architecture spec (JSON):\n{spec.to_json()}"), out_dir)

    def repair(self, spec: ArchitectureSpec, project_dir: str | Path, report: str) -> list[str]:
        """Show the model the current project and the verifier's failures; apply the files it changes."""
        current = "\n\n".join(f"=== {p} ===\n{c}" for p, c in read_project(Path(project_dir)).items())
        prompt = (f"Architecture spec (JSON):\n{spec.to_json()}\n\nCURRENT PROJECT FILES:\n{current}\n\n"
                  f"VERIFICATION FAILURES:\n{report}")
        return self._write(self.ask(prompt, extra_system=REPAIR), project_dir)
