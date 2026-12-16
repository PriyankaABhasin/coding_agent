"""Project constraint checks on Python code, done on the AST.

Rules (from the PRD constraints for this project):
  NO-ORM       Code must not import an ORM or a query-builder library.
  SQL-DYNAMIC  Code must not build SQL text from variables. Use parameters.

SQL-DYNAMIC is a heuristic. It finds SQL text that is built with an f-string, "%",
.format(), or "+", and that is passed to a database call, directly or through a
variable in the same scope. A line with the comment `# sql-ok: <reason>` is skipped.
Use that comment only when the dynamic part is not user input (for example, a
column name that comes from a fixed list).
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .python_ast import DEF_NODES

BANNED_PY_MODULES = {
    "sqlalchemy", "sqlmodel", "peewee", "tortoise", "pony", "sqlobject", "storm",
    "ormar", "piccolo", "pypika", "sqlbuilder", "orator", "flask_sqlalchemy",
}
BANNED_JS_PACKAGES = {
    "prisma", "@prisma/client", "typeorm", "sequelize", "drizzle-orm", "knex", "mikro-orm",
    "@mikro-orm/core", "objection", "bookshelf", "waterline", "kysely", "mongoose",
}
DB_CALL_NAMES = {
    "execute", "executemany", "fetch", "fetchrow", "fetchval", "fetchall", "mogrify", "raw",
}
SKIP_DIRS = {".git", "graphify-out", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line} [{self.rule}] {self.message}"


def _banned_import(name: str) -> bool:
    root = name.split(".")[0]
    if root in BANNED_PY_MODULES:
        return True
    return name == "django.db.models" or name.startswith("django.db.models.")


def _is_str_const(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_dynamic_text(node: ast.AST) -> bool:
    """True if the expression builds text from something that is not a plain string."""
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in node.values)
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Mod) and (_is_str_const(node.left) or isinstance(node.left, ast.JoinedStr)):
            return True
        if isinstance(node.op, ast.Add):
            return any(_is_dynamic_text(side) or not _is_str_const(side) for side in (node.left, node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return True
    return False


class _Scope(ast.NodeVisitor):
    """Walk one file. Keep track of names that hold dynamic text, per function."""

    def __init__(self, path: str, lines: list[str]):
        self.path, self.lines, self.findings = path, lines, []
        self.dynamic: list[set[str]] = [set()]

    def _suppressed(self, line: int) -> bool:
        return 0 < line <= len(self.lines) and "sql-ok" in self.lines[line - 1]

    def _scoped(self, node: ast.AST) -> None:
        self.dynamic.append(set())
        self.generic_visit(node)
        self.dynamic.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _scoped

    def visit_Assign(self, node: ast.Assign) -> None:
        if _is_dynamic_text(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.dynamic[-1].add(target.id)
        else:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.dynamic[-1].discard(target.id)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else None
        if name in DB_CALL_NAMES and node.args:
            first = node.args[0]
            held = isinstance(first, ast.Name) and any(first.id in scope for scope in self.dynamic)
            if (_is_dynamic_text(first) or held) and not self._suppressed(node.lineno) and not self._suppressed(first.lineno):
                self.findings.append(
                    Finding(self.path, node.lineno, "SQL-DYNAMIC",
                            f"SQL text for .{name}() is built from variables. Use a constant SQL string with parameters.")
                )
        self.generic_visit(node)


def check_python_source(source: str, path: str) -> list[Finding]:
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as error:
        return [Finding(path, error.lineno or 1, "SYNTAX", f"syntax error: {error.msg}")]
    findings: list[Finding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _banned_import(alias.name):
                    findings.append(Finding(path, node.lineno, "NO-ORM", f"import of '{alias.name}' is not allowed (ORM or query builder)."))
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            if any(_banned_import(n) for n in names):
                findings.append(Finding(path, node.lineno, "NO-ORM", f"import from '{node.module}' is not allowed (ORM or query builder)."))
    scope = _Scope(path, source.splitlines())
    scope.visit(tree)
    return findings + scope.findings


def check_manifest(path: Path, shown: str) -> list[Finding]:
    """Check dependency files for banned packages."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    found: list[Finding] = []
    names: list[str] = []
    if path.name == "package.json":
        try:
            data = json.loads(text)
        except ValueError:
            return []
        for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            names += list((data.get(key) or {}))
        banned = BANNED_JS_PACKAGES
    elif path.name == "pyproject.toml":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return []
        deps = list((data.get("project") or {}).get("dependencies") or [])
        for group in ((data.get("project") or {}).get("optional-dependencies") or {}).values():
            deps += group
        names = [re.split(r"[<>=!~;\[ ]", d, maxsplit=1)[0].strip().lower().replace("_", "-") for d in deps]
        banned = {m.replace("_", "-") for m in BANNED_PY_MODULES}
    elif path.name.startswith("requirements") and path.suffix == ".txt":
        names = [re.split(r"[<>=!~;\[ ]", line.strip(), maxsplit=1)[0].lower().replace("_", "-")
                 for line in text.splitlines() if line.strip() and not line.startswith(("#", "-"))]
        banned = {m.replace("_", "-") for m in BANNED_PY_MODULES}
    else:
        return []
    for name in names:
        if name in banned:
            found.append(Finding(shown, 1, "NO-ORM", f"dependency '{name}' is not allowed (ORM or query builder)."))
    return found


def iter_files(root: Path, start: Path):
    if start.is_file():
        yield start
        return
    for path in sorted(start.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            yield path


def check_tree(root: Path, start: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in iter_files(root, start):
        shown = str(path.relative_to(root))
        if path.suffix == ".py":
            try:
                findings += check_python_source(path.read_text(encoding="utf-8"), shown)
            except (OSError, UnicodeDecodeError):
                continue
        else:
            findings += check_manifest(path, shown)
    return findings
