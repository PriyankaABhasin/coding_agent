"""Apply a model-written edit plan to a code tree, in memory, all-or-nothing.

Ops (all paths relative, inside the repo):
  write_file    {path, content}            create or fully replace any text file
  upsert_symbol {path, symbol, code}       .py: replace or add one function/class/method (AST-located)
  delete_symbol {path, symbol}             .py
  add_import    {path, statement}          .py
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath

from codegen import ast_edit
from codegen.ast_edit import EditError

PY_OPS = {"upsert_symbol", "delete_symbol", "add_import"}
SKIP_DIRS = {".git", "vendor", "__pycache__", "node_modules", ".venv", "venv", "out", ".pytest_cache"}


def safe_path(path) -> str:
    if not isinstance(path, str) or not path:
        raise EditError("path must be a non-empty string")
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or "\\" in path or "\x00" in path:
        raise EditError(f"unsafe path '{path}'")
    return p.as_posix()


class Tree:
    """Files on disk plus an in-memory overlay of pending changes."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.changed: dict[str, str] = {}

    def get(self, path: str) -> str | None:
        if path in self.changed:
            return self.changed[path]
        f = (self.root / path).resolve()
        if self.root not in f.parents or not f.is_file():
            return None
        try:
            return f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise EditError(f"'{path}' is not a UTF-8 text file")

    def py_files(self) -> list[str]:
        out = []
        for f in sorted(self.root.rglob("*.py")):
            rel = f.relative_to(self.root)
            if not (set(rel.parts[:-1]) & SKIP_DIRS) and not any(p.startswith(".") for p in rel.parts):
                out.append(rel.as_posix())
        return out

    def outline(self, limit: int = 60_000) -> str:
        parts, size = [], 0
        for rel in self.py_files():
            try:
                o = ast_edit.outline(self.get(rel) or "")
            except EditError:
                o = "(unparseable)"
            block = f"{rel}\n{o or '  (no functions or classes)'}\n"
            size += len(block)
            if size > limit:
                parts.append("... outline truncated ...")
                break
            parts.append(block)
        return "\n".join(parts) or "(no Python files yet)"


def apply_ops(tree: Tree, ops: list) -> dict[str, str]:
    """Mutates only tree.changed; raises EditError naming the failing op. Returns changed files."""
    if not isinstance(ops, list):
        raise EditError("'ops' must be a list")
    for i, op in enumerate(ops):
        try:
            _apply(tree, op)
        except EditError as e:
            raise EditError(f"op {i} ({op.get('op') if isinstance(op, dict) else '?'}): {e}") from None
        except KeyError as e:
            raise EditError(f"op {i}: missing field {e}") from None
    return dict(tree.changed)


def _apply(tree: Tree, op) -> None:
    if not isinstance(op, dict):
        raise EditError("each op must be an object")
    kind, path = op.get("op"), safe_path(op.get("path"))
    if kind == "write_file":
        content = op["content"]
        if not isinstance(content, str):
            raise EditError("content must be a string")
        if path.endswith(".py"):
            ast_edit._parse(content, path)
        tree.changed[path] = content
        return
    if kind not in PY_OPS:
        raise EditError(f"unknown op '{kind}'")
    if not path.endswith(".py"):
        raise EditError(f"{kind} works on .py files only; use write_file for '{path}'")
    src = tree.get(path)
    if src is None:
        if kind != "upsert_symbol" and kind != "add_import":
            raise EditError(f"file '{path}' does not exist")
        src = ""
    if kind == "upsert_symbol":
        tree.changed[path] = ast_edit.upsert_symbol(src, op["symbol"], op["code"])
    elif kind == "delete_symbol":
        tree.changed[path] = ast_edit.delete_symbol(src, op["symbol"])
    else:
        tree.changed[path] = ast_edit.add_import(src, op["statement"])
