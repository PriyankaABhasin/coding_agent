"""AST-based code tools for Python files: outline, read, replace, add, delete, checks."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from ..ast_tools import constraints, python_ast
from .paths import ToolError, resolve_in_workspace, workspace_root
from .write import atomic_write_bytes

MAX_SOURCE_BYTES = 2 * 1024 * 1024
TEST_TIMEOUT_SECONDS = 120
TEST_OUTPUT_CHARS = 20_000


def _python_file(path: str) -> tuple[Path, Path, str]:
    """Resolve a path to an existing .py file. Return (root, file, text)."""
    root = workspace_root()
    target = resolve_in_workspace(path, root)
    if target.suffix != ".py":
        raise ToolError("this tool supports Python files (.py) only. Use read_file and write_file for other files.")
    if not target.is_file():
        raise ToolError(f"file not found: {target.relative_to(root)}")
    if target.stat().st_size > MAX_SOURCE_BYTES:
        raise ToolError("file is too large for this tool.")
    try:
        return root, target, target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ToolError("file is not valid UTF-8 text.") from None


def _save(target: Path, text: str) -> None:
    atomic_write_bytes(target, text.encode("utf-8"))


def list_symbols(path: str) -> str:
    root, target, text = _python_file(path)
    shown = str(target.relative_to(root))
    return f"{shown}\n{python_ast.outline(text, shown)}"


def read_symbol(path: str, symbol: str) -> str:
    root, target, text = _python_file(path)
    shown = str(target.relative_to(root))
    tree = python_ast.parse_source(text, shown)
    found = python_ast.find_symbol(python_ast.collect_symbols(tree), symbol)
    lines = text.splitlines()
    body = "\n".join(f"{n:>6}\t{lines[n - 1]}" for n in range(found.start, found.end + 1))
    return f"{shown} {found.qualname} (lines {found.start}-{found.end})\n{body}"


def replace_symbol(path: str, symbol: str, new_source: str) -> str:
    root, target, text = _python_file(path)
    shown = str(target.relative_to(root))
    new_text = python_ast.replace_symbol_text(text, symbol, new_source, shown)
    _save(target, new_text)
    return f"Replaced {symbol} in {shown}. The file parses without errors."


def add_symbol(path: str, source: str, parent: str | None = None, after: str | None = None) -> str:
    root, target, text = _python_file(path)
    shown = str(target.relative_to(root))
    new_text = python_ast.add_symbol_text(text, source, shown, parent=parent, after=after)
    _save(target, new_text)
    place = f"in class {parent}" if parent else "at module level"
    return f"Added the definition {place} in {shown}. The file parses without errors."


def delete_symbol(path: str, symbol: str) -> str:
    root, target, text = _python_file(path)
    shown = str(target.relative_to(root))
    new_text = python_ast.delete_symbol_text(text, symbol, shown)
    _save(target, new_text)
    return f"Deleted {symbol} from {shown}. The file parses without errors."


def check_syntax(path: str = ".") -> str:
    root = workspace_root()
    start = resolve_in_workspace(path, root)
    if not start.exists():
        raise ToolError(f"path not found: {path}")
    problems: list[str] = []
    checked = 0
    for file in constraints.iter_files(root, start):
        shown = file.relative_to(root)
        try:
            if file.suffix == ".py":
                compile(file.read_text(encoding="utf-8"), str(shown), "exec", dont_inherit=True)
            elif file.suffix == ".json":
                json.loads(file.read_text(encoding="utf-8"))
            elif file.suffix == ".toml":
                tomllib.loads(file.read_text(encoding="utf-8"))
            else:
                continue
            checked += 1
        except SyntaxError as error:
            problems.append(f"{shown}:{error.lineno or 1} syntax error: {error.msg}")
        except (ValueError, tomllib.TOMLDecodeError) as error:
            problems.append(f"{shown} invalid {file.suffix[1:]}: {error}")
        except (OSError, UnicodeDecodeError):
            problems.append(f"{shown} cannot be read as UTF-8 text.")
    if problems:
        return "SYNTAX PROBLEMS:\n" + "\n".join(problems)
    return f"No syntax problems. Checked {checked} file(s) (.py, .json, .toml)."


def check_constraints(path: str = ".") -> str:
    root = workspace_root()
    start = resolve_in_workspace(path, root)
    if not start.exists():
        raise ToolError(f"path not found: {path}")
    findings = constraints.check_tree(root, start)
    if not findings:
        return "No violations. (Checked: no ORM or query-builder imports or dependencies, no SQL built from variables.)"
    return "VIOLATIONS:\n" + "\n".join(str(f) for f in findings)


def run_tests(path: str = ".") -> str:
    """Run pytest in the workspace. Output is cut to a size limit. Secrets are not passed on."""
    root = workspace_root()
    target = resolve_in_workspace(path, root)
    secret_markers = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
    env = {k: v for k, v in os.environ.items() if not any(m in k.upper() for m in secret_markers)}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "--no-header", str(target)],
            cwd=root, env=env, capture_output=True, text=True, timeout=TEST_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"tests did not finish within {TEST_TIMEOUT_SECONDS} seconds.") from None
    output = (done.stdout + done.stderr).strip()
    if len(output) > TEST_OUTPUT_CHARS:
        output = "... (output cut)\n" + output[-TEST_OUTPUT_CHARS:]
    if "No module named pytest" in output:
        raise ToolError("pytest is not installed for the interpreter that runs this tool.")
    status = "PASSED" if done.returncode == 0 else f"FAILED (exit code {done.returncode})"
    return f"{status}\n{output}"
