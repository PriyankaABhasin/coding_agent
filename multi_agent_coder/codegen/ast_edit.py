"""Structure-aware edits to Python source.

The AST finds WHERE things are (exact line spans, decorators included); edits then splice
those lines. We never re-print the tree with ast.unparse, because that would destroy
comments, blank lines and formatting everywhere else in the file. Every result is
re-parsed so a bad edit is rejected instead of written.
"""
from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class EditError(ValueError):
    """Message is shown to the model, so it must say how to fix the problem."""


@dataclass(frozen=True)
class Sym:
    name: str
    node: ast.AST
    start: int  # 1-based, first decorator line if any
    end: int    # 1-based inclusive
    indent: int


def _parse(src: str, what: str = "file") -> ast.Module:
    try:
        return ast.parse(src)
    except SyntaxError as e:
        raise EditError(f"{what}: syntax error on line {e.lineno}: {e.msg}") from None


def _sym(name: str, n: ast.AST) -> Sym:
    start = min([n.lineno] + [d.lineno for d in n.decorator_list])
    return Sym(name, n, start, n.end_lineno, n.col_offset)


def find_symbols(src: str) -> dict[str, list[Sym]]:
    """Top-level functions/classes as 'name', methods as 'Class.method'. Duplicates are kept."""
    out: dict[str, list[Sym]] = {}
    for n in _parse(src).body:
        if isinstance(n, DEFS):
            out.setdefault(n.name, []).append(_sym(n.name, n))
            if isinstance(n, ast.ClassDef):
                for m in n.body:
                    if isinstance(m, DEFS):
                        q = f"{n.name}.{m.name}"
                        out.setdefault(q, []).append(_sym(q, m))
    return out


def outline(src: str) -> str:
    """Compact signature map of a module, for showing a model existing code."""
    lines: list[str] = []

    def doc(n):
        d = ast.get_docstring(n)
        return f"  # {d.splitlines()[0]}" if d else ""

    def sig(n, pad):
        if isinstance(n, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in n.bases)
            return f"{pad}class {n.name}({bases})" if bases else f"{pad}class {n.name}"
        kw = "async def" if isinstance(n, ast.AsyncFunctionDef) else "def"
        ret = f" -> {ast.unparse(n.returns)}" if n.returns else ""
        return f"{pad}{kw} {n.name}({ast.unparse(n.args)}){ret}"

    for n in _parse(src).body:
        if isinstance(n, DEFS):
            lines.append(f"{sig(n, '')}  [L{_sym(n.name, n).start}-{n.end_lineno}]{doc(n)}")
            if isinstance(n, ast.ClassDef):
                lines += [f"{sig(m, '    ')}  [L{_sym('', m).start}-{m.end_lineno}]{doc(m)}"
                          for m in n.body if isinstance(m, DEFS)]
    return "\n".join(lines)


def _indent(code: str, n: int) -> str:
    """Indent code by n spaces without touching lines inside multi-line strings."""
    if not n:
        return code
    skip: set[int] = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, (ast.Constant, ast.JoinedStr)) and getattr(node, "end_lineno", None) \
                and node.end_lineno > node.lineno and (not isinstance(node, ast.Constant) or isinstance(node.value, (str, bytes))):
            skip.update(range(node.lineno + 1, node.end_lineno + 1))
    pad = " " * n
    return "".join(l if (i in skip or not l.strip()) else pad + l
                   for i, l in enumerate(code.splitlines(keepends=True), 1))


def _single_def(code: str, expected: str) -> str:
    code = textwrap.dedent(code).strip("\n") + "\n"
    body = _parse(code, "code").body
    if len(body) != 1 or not isinstance(body[0], DEFS):
        raise EditError("code must contain exactly one function or class definition (put imports in add_import ops)")
    if body[0].name != expected:
        raise EditError(f"code defines '{body[0].name}' but symbol is '{expected}'")
    return code


def _unique(syms: dict[str, list[Sym]], name: str) -> Sym | None:
    found = syms.get(name, [])
    if len(found) > 1:
        raise EditError(f"'{name}' is defined {len(found)} times (e.g. property setters or overloads); "
                        "edit it with write_file instead")
    return found[0] if found else None


def _check(result: str) -> str:
    _parse(result, "result of edit")
    return result


def upsert_symbol(src: str, symbol: str, code: str) -> str:
    """Replace the function/class/method `symbol` with `code`, or add it if absent."""
    new = _single_def(code, symbol.rsplit(".", 1)[-1])
    syms = find_symbols(src)
    lines = src.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    old = _unique(syms, symbol)
    if old:
        lines[old.start - 1:old.end] = _indent(new, old.indent).splitlines(keepends=True)
    elif "." in symbol:
        cls_name = symbol.rsplit(".", 1)[0]
        cls = _unique(syms, cls_name)
        if cls is None or not isinstance(cls.node, ast.ClassDef):
            raise EditError(f"class '{cls_name}' not found; upsert the class first")
        body_indent = cls.node.body[0].col_offset
        lines[cls.end:cls.end] = ["\n"] + _indent(new, body_indent).splitlines(keepends=True)
    else:
        if lines:
            lines += ["\n", "\n"]
        lines += new.splitlines(keepends=True)
    return _check("".join(lines))


def delete_symbol(src: str, symbol: str) -> str:
    sym = _unique(find_symbols(src), symbol)
    if sym is None:
        raise EditError(f"symbol '{symbol}' not found")
    lines = src.splitlines(keepends=True)
    del lines[sym.start - 1:sym.end]
    i = sym.start - 1  # collapse the blank-line gap the deletion left behind
    while 0 < i < len(lines) and not lines[i].strip() and not lines[i - 1].strip():
        del lines[i]
    return _check("".join(lines))


def _import_keys(node) -> set[tuple]:
    if isinstance(node, ast.Import):
        return {(None, 0, a.name, a.asname) for a in node.names}
    return {(node.module, node.level, a.name, a.asname) for a in node.names}


def add_import(src: str, statement: str) -> str:
    """Add an import after the existing imports (or the docstring); no-op if already imported."""
    stmt = textwrap.dedent(statement).strip()
    body = _parse(stmt, "import").body
    if len(body) != 1 or not isinstance(body[0], (ast.Import, ast.ImportFrom)):
        raise EditError("statement must be a single import")
    new = body[0]
    tree = _parse(src)
    have: set[tuple] = set()
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            have |= _import_keys(n)
    if _import_keys(new) <= have:
        return src
    is_future = isinstance(new, ast.ImportFrom) and new.module == "__future__"
    anchor, has_imports = 0, False
    for i, n in enumerate(tree.body):
        if i == 0 and isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant) \
                and isinstance(n.value.value, str):
            anchor = n.end_lineno  # module docstring
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            futures = isinstance(n, ast.ImportFrom) and n.module == "__future__"
            if not is_future or futures:
                anchor, has_imports = n.end_lineno, True
    lines = src.splitlines(keepends=True)
    if anchor and not lines[anchor - 1].endswith("\n"):
        lines[anchor - 1] += "\n"
    insert = [stmt + "\n"]
    if not has_imports and anchor < len(lines) and lines[anchor].strip():
        insert.append("\n")
    if not has_imports and anchor:
        insert.insert(0, "\n")
    lines[anchor:anchor] = insert
    return _check("".join(lines))
