"""Chapter 1, Topics 5 and 8: the toolset (read, write/edit, search, run_command) as plain functions.

These are the raw capabilities only. No tool descriptions or invokers yet: those
come later, when we decide what the model is allowed to see and call.

Every function is bound to a `root` folder and refuses to touch anything outside
it. Every failure raises ToolError with a short message the model can act on.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_CHARS = 6000          # cap on any one output, so a huge file cannot flood the context
MAX_MATCHES = 50
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv"}
# run_command never uses a shell, and only these programs may start. Add to it on purpose.
ALLOWED_COMMANDS = {"python", "py", "pytest", "semgrep", "bandit", "git", "ruff"}


class ToolError(Exception):
    """A tool could not do what was asked. The message says why."""


@dataclass
class Match:
    path: str
    line: int
    text: str


@dataclass
class CommandResult:
    returncode: int
    output: str  # stdout then stderr, capped


def safe_path(root: Path, path: str) -> Path:
    """Resolve `path` under `root`, or raise. Blocks ../ and absolute paths that escape."""
    # resolve() follows symlinks and removes "..", so the check sees where we would really write.
    full = (root / path).resolve()
    if not full.is_relative_to(root.resolve()):
        raise ToolError(f"{path!r} is outside the workspace")
    return full


def _cap(text: str) -> str:
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS] + f"\n[truncated: {len(text) - MAX_CHARS} more characters]"


def read_file(root: Path, path: str, start: int = 1, end: int | None = None) -> str:
    """Lines start..end (1-based, inclusive), each prefixed with its line number.

    Numbered output lets the model cite exact lines, which the output contract needs."""
    full = safe_path(root, path)
    if not full.is_file():
        raise ToolError(f"{path} does not exist")
    try:
        lines = full.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        raise ToolError(f"{path} is not a UTF-8 text file") from None
    if start < 1 or (end is not None and end < start):
        raise ToolError("start must be >= 1 and end >= start")
    chosen = lines[start - 1:end]
    return _cap("\n".join(f"{n}: {t}" for n, t in enumerate(chosen, start)))


def write_file(root: Path, path: str, content: str) -> str:
    """Create or overwrite a file, making parent folders as needed."""
    full = safe_path(root, path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return f"wrote {len(content)} characters to {path}"


def edit_file(root: Path, path: str, old: str, new: str) -> str:
    """Replace `old` with `new`, only if `old` occurs exactly once.

    Exactly once, so an edit can never silently change the wrong spot."""
    full = safe_path(root, path)
    if not full.is_file():
        raise ToolError(f"{path} does not exist")
    text = full.read_text(encoding="utf-8")
    count = text.count(old) if old else 0
    if count != 1:
        raise ToolError(f"old text must occur exactly once in {path}; found {count}")
    full.write_text(text.replace(old, new), encoding="utf-8")
    return f"edited {path}"


def find_files(root: Path, pattern: str = "*") -> list[str]:
    """Paths (relative, forward slashes) whose name matches a glob such as "*.py"."""
    found = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_file() and not SKIP_DIRS & set(rel.parts) and fnmatch.fnmatch(p.name, pattern):
            found.append(rel.as_posix())
    return found[:200]


def search_text(root: Path, query: str, glob: str = "*", regex: bool = False) -> list[Match]:
    """Lines containing `query` (plain text, or a regex) in files matching `glob`."""
    try:
        rx = re.compile(query if regex else re.escape(query))
    except re.error as exc:
        raise ToolError(f"bad regex: {exc}") from None
    matches: list[Match] = []
    for rel in find_files(root, glob):
        try:
            lines = (root / rel).read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue  # binary file: nothing to search
        for n, text in enumerate(lines, 1):
            if rx.search(text):
                matches.append(Match(rel, n, text.strip()[:200]))
                if len(matches) >= MAX_MATCHES:
                    return matches
    return matches


def run_command(root: Path, argv: list[str], timeout: float = 30.0) -> CommandResult:
    """Run an allow-listed program inside `root`. argv is a list: no shell, so no injection via ; or &&."""
    if not argv or argv[0] not in ALLOWED_COMMANDS:
        raise ToolError(f"{argv[0] if argv else ''!r} is not allowed; allowed: {', '.join(sorted(ALLOWED_COMMANDS))}")
    try:
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ToolError(f"command timed out after {timeout:g}s") from None
    except FileNotFoundError:
        raise ToolError(f"{argv[0]} is not installed") from None
    return CommandResult(done.returncode, _cap(done.stdout + done.stderr))
