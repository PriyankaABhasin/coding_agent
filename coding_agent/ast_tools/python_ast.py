"""Python source analysis and editing with the standard `ast` module.

The AST is used to find exact line ranges and to check that code is valid.
Edits are text splices on those line ranges. This keeps comments, blank lines,
and formatting that `ast.unparse` would lose.
"""

from __future__ import annotations

import ast
import io
import textwrap
import tokenize
from dataclasses import dataclass

from ..tools.paths import ToolError

DEF_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Symbol:
    qualname: str  # "Class.method" or "function"
    name: str
    kind: str  # class, function, async function, method, async method
    start: int  # first line, 1-based, includes decorators
    end: int  # last line, 1-based, inclusive
    signature: str
    doc: str
    depth: int  # 0 for module level, 1 for a member of a class
    node: ast.AST


@dataclass(frozen=True)
class Variable:
    name: str
    line: int


def parse_source(source: str, filename: str = "<source>") -> ast.Module:
    try:
        return ast.parse(source, filename=filename)
    except SyntaxError as error:
        where = f"line {error.lineno}" + (f", column {error.offset}" if error.offset else "")
        raise ToolError(f"syntax error in {filename} at {where}: {error.msg}") from None


def _signature(node: ast.AST) -> str:
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(b) for b in node.bases] + [
            f"{k.arg}={ast.unparse(k.value)}" for k in node.keywords if k.arg
        ]
        return f"class {node.name}" + (f"({', '.join(bases)})" if bases else "")
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {node.name}({ast.unparse(node.args)}){returns}"


def _start_line(node: ast.AST) -> int:
    lines = [node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]
    return min(lines)


def _make_symbol(node: ast.AST, parent: ast.ClassDef | None) -> Symbol:
    is_class = isinstance(node, ast.ClassDef)
    is_async = isinstance(node, ast.AsyncFunctionDef)
    if is_class:
        kind = "class"
    elif parent is not None:
        kind = "async method" if is_async else "method"
    else:
        kind = "async function" if is_async else "function"
    doc = (ast.get_docstring(node) or "").strip().splitlines()
    return Symbol(
        qualname=f"{parent.name}.{node.name}" if parent is not None else node.name,
        name=node.name,
        kind=kind,
        start=_start_line(node),
        end=node.end_lineno,
        signature=_signature(node),
        doc=doc[0] if doc else "",
        depth=1 if parent is not None else 0,
        node=node,
    )


def collect_symbols(tree: ast.Module) -> list[Symbol]:
    """Module-level classes and functions, and the direct members of those classes."""
    symbols: list[Symbol] = []
    for node in tree.body:
        if isinstance(node, DEF_NODES):
            symbols.append(_make_symbol(node, None))
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, DEF_NODES):
                        symbols.append(_make_symbol(member, node))
    return symbols


def collect_variables(tree: ast.Module) -> list[Variable]:
    found: list[Variable] = []
    for node in tree.body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                found.append(Variable(target.id, node.lineno))
    return found


def find_symbol(symbols: list[Symbol], qualname: str) -> Symbol:
    for symbol in symbols:
        if symbol.qualname == qualname:
            return symbol
    names = ", ".join(s.qualname for s in symbols) or "none"
    raise ToolError(f"symbol '{qualname}' not found. Symbols in this file: {names}.")


def outline(source: str, filename: str) -> str:
    tree = parse_source(source, filename)
    rows: list[str] = []
    imports = sum(isinstance(n, (ast.Import, ast.ImportFrom)) for n in tree.body)
    if imports:
        rows.append(f"({imports} import statements)")
    variables = collect_variables(tree)
    if variables:
        rows.append("variables: " + ", ".join(f"{v.name} (line {v.line})" for v in variables))
    for symbol in collect_symbols(tree):
        doc = f"  # {symbol.doc}" if symbol.doc else ""
        rows.append(f"{'    ' * symbol.depth}L{symbol.start}-{symbol.end}  {symbol.qualname}: {symbol.signature}{doc}")
    return "\n".join(rows) if rows else "(no classes, functions, or variables)"


# ---- editing -------------------------------------------------------------------------------


def _protected_lines(source: str) -> set[int]:
    """Line numbers (1-based) that are inside a multi-line string. Indenting them changes the string."""
    protected: set[int] = set()
    fstring_start = getattr(tokenize, "FSTRING_START", None)
    fstring_end = getattr(tokenize, "FSTRING_END", None)
    stack: list[int] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.STRING and token.end[0] > token.start[0]:
                protected.update(range(token.start[0] + 1, token.end[0] + 1))
            elif fstring_start is not None and token.type == fstring_start:
                stack.append(token.start[0])
            elif fstring_end is not None and token.type == fstring_end and stack:
                first = stack.pop()
                if token.end[0] > first:
                    protected.update(range(first + 1, token.end[0] + 1))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass  # the caller parses the text and reports the real error
    return protected


def indent_source(source: str, prefix: str) -> str:
    """Indent each line by `prefix`, except lines inside multi-line strings and blank lines."""
    if not prefix:
        return source
    protected = _protected_lines(source)
    out = []
    for number, line in enumerate(source.splitlines(), start=1):
        out.append(line if (number in protected or not line.strip()) else prefix + line)
    return "\n".join(out)


def parse_definition(new_source: str) -> tuple[str, ast.AST]:
    """Check that `new_source` is exactly one function or class. Return (clean source, node)."""
    clean = textwrap.dedent(new_source).strip("\n")
    if not clean.strip():
        raise ToolError("source is empty.")
    tree = parse_source(clean, "<new source>")
    if len(tree.body) != 1 or not isinstance(tree.body[0], DEF_NODES):
        raise ToolError(
            "source must hold exactly one function or class definition and nothing else "
            "(no imports, no variables, no second definition). Use write_file for other changes."
        )
    return clean, tree.body[0]


def _eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def replace_symbol_text(text: str, qualname: str, new_source: str, filename: str) -> str:
    tree = parse_source(text, filename)
    symbol = find_symbol(collect_symbols(tree), qualname)
    clean, node = parse_definition(new_source)
    if node.name != symbol.name:
        raise ToolError(
            f"the new definition is named '{node.name}', but the symbol is '{symbol.name}'. "
            "To rename, add the new symbol and delete the old one."
        )
    lines = text.splitlines(keepends=True)
    first = lines[symbol.start - 1]
    prefix = first[: len(first) - len(first.lstrip())]
    eol = _eol(text)
    block = indent_source(clean, prefix).replace("\n", eol) + eol
    new_text = "".join(lines[: symbol.start - 1]) + block + "".join(lines[symbol.end :])
    parse_source(new_text, filename)  # the whole file must stay valid
    return new_text


def add_symbol_text(text: str, new_source: str, filename: str, parent: str | None = None, after: str | None = None) -> str:
    tree = parse_source(text, filename)
    symbols = collect_symbols(tree)
    clean, node = parse_definition(new_source)
    lines = text.splitlines(keepends=True)
    eol = _eol(text)

    parent_symbol = None
    if parent:
        parent_symbol = find_symbol(symbols, parent)
        if parent_symbol.kind != "class":
            raise ToolError(f"parent '{parent}' is not a class.")
        siblings = [s for s in symbols if s.depth == 1 and s.qualname.startswith(parent_symbol.name + ".")]
    else:
        siblings = [s for s in symbols if s.depth == 0]
    if node.name in {s.name for s in siblings}:
        where = f"class {parent}" if parent else "this file"
        raise ToolError(f"'{node.name}' already exists in {where}. Use replace_symbol to change it.")

    anchor = None
    if after:
        anchor = find_symbol(symbols, after)
        if anchor not in siblings:
            raise ToolError(f"'{after}' is not in the same scope. Set parent to its class, or leave parent empty for module level.")
        insert_after = anchor.end
    elif parent_symbol is not None:
        insert_after = parent_symbol.end
    else:
        insert_after = len(lines)

    if parent_symbol is not None:
        ref = anchor or (siblings[0] if siblings else None)
        ref_line = lines[ref.start - 1] if ref else lines[parent_symbol.node.body[0].lineno - 1]
        prefix = ref_line[: len(ref_line) - len(ref_line.lstrip())]
        gap = 1
    else:
        prefix, gap = "", 2

    block = indent_source(clean, prefix).replace("\n", eol)
    head = "".join(lines[:insert_after]).rstrip("\r\n")
    tail = "".join(lines[insert_after:]).lstrip("\r\n")
    parts = []
    if head:
        parts.append(head + eol * (gap + 1))
    parts.append(block + eol)
    if tail:
        tail_gap = 1 if (parent_symbol is not None and tail[:1] in " \t") else 2
        parts.append(eol * tail_gap + tail)
    new_text = "".join(parts)
    parse_source(new_text, filename)
    return new_text


def delete_symbol_text(text: str, qualname: str, filename: str) -> str:
    tree = parse_source(text, filename)
    symbol = find_symbol(collect_symbols(tree), qualname)
    lines = text.splitlines(keepends=True)
    start, end = symbol.start - 1, symbol.end
    # remove the blank lines that follow, so that no extra gap is left
    while end < len(lines) and not lines[end].strip():
        end += 1
    new_text = "".join(lines[:start]) + "".join(lines[end:])
    parse_source(new_text, filename)  # fails if a class is left with an empty body
    return new_text
