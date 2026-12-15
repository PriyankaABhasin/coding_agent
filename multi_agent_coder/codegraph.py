"""Knowledge graph of a repository, built and queried with graphify (https://github.com/Graphify-Labs/graphify).

graphify parses code with tree-sitter (no LLM, nothing leaves the machine) into a graph of
symbols, files and relations (calls, imports, inherits...). This wrapper makes it run
WHENEVER IT IS NEEDED: every query first checks a fingerprint of the repo's files and runs
`graphify update` if anything changed since the graph was built (incremental, about a second
for a small repo). Nothing has to remember to rebuild it, and files an agent wrote a moment
ago are visible to the next query.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

OUT_DIR = "graphify-out"
SKIP_DIRS = {".git", "vendor", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", OUT_DIR}
MAX_OUTPUT = 20_000

Runner = Callable[[list[str], Path], "subprocess.CompletedProcess[str]"]


class GraphError(Exception):
    """Message is shown to the model/user and says how to fix the problem."""


def _graphify_command() -> list[str]:
    if os.environ.get("MAC_GRAPHIFY"):
        return shlex.split(os.environ["MAC_GRAPHIFY"])
    if importlib.util.find_spec("graphify"):
        return [sys.executable, "-m", "graphify"]
    if shutil.which("graphify"):
        return ["graphify"]
    raise GraphError("graphify is not installed: run `pip install -r requirements.txt` (package 'graphifyy')")


def _run(args: list[str], cwd: Path) -> "subprocess.CompletedProcess[str]":
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise GraphError(f"graphify timed out: {' '.join(args[-3:])}") from None


def _arg(value: str, what: str, limit: int = 1000) -> str:
    value = (value or "").strip()
    if not value:
        raise GraphError(f"{what} must not be empty")
    if len(value) > limit:
        raise GraphError(f"{what} is too long (max {limit} characters)")
    if value.startswith("-"):  # would be parsed as a CLI flag
        raise GraphError(f"{what} must not start with '-'")
    return value


class CodeGraph:
    def __init__(self, root: str | Path, runner: Runner = _run):
        self.root = Path(root).resolve()
        self._runner = runner
        self.graph_path = self.root / OUT_DIR / "graph.json"
        self._stamp = self.root / OUT_DIR / ".mac_fingerprint"

    # ---- freshness ----
    def _files(self):
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for f in sorted(filenames):
                if not f.startswith("."):
                    yield Path(dirpath, f)

    def has_files(self) -> bool:
        return next(self._files(), None) is not None

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for p in self._files():
            st = p.stat()
            h.update(f"{p.relative_to(self.root).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n".encode())
        return h.hexdigest()

    def is_fresh(self) -> bool:
        return self.graph_path.is_file() and self._stamp.is_file() and self._stamp.read_text() == self.fingerprint()

    def ensure_fresh(self) -> bool:
        """Build or update the graph if the repo changed. Returns True if it ran."""
        if not self.has_files():
            raise GraphError("the repository has no files to index yet")
        if self.is_fresh():
            return False
        fp = self.fingerprint()  # taken BEFORE building: a change during the build stays detectable
        # --force: we own freshness, and graphify otherwise refuses to shrink the graph after deletions.
        res = self._runner([*_graphify_command(), "update", str(self.root), "--force"], self.root)
        if res.returncode != 0 or not self.graph_path.is_file():
            tail = (res.stderr or res.stdout or "").strip()[-500:]
            raise GraphError(f"graphify update failed: {tail}")
        self._stamp.write_text(fp)
        return True

    # ---- queries (each one refreshes first) ----
    def _query(self, *args: str) -> str:
        self.ensure_fresh()
        res = self._runner([*_graphify_command(), *args, "--graph", str(self.graph_path)], self.root)
        out = (res.stdout or "").strip()
        if res.returncode != 0:
            raise GraphError((res.stderr or out or "graphify failed").strip()[-500:])
        if len(out) > MAX_OUTPUT:
            out = out[:MAX_OUTPUT] + "\n[output truncated; ask a narrower question or lower the budget]"
        return out or "(no results)"

    def query(self, question: str, budget: int = 2000, depth: int = 2) -> str:
        return self._query("query", _arg(question, "question"),
                           "--budget", str(max(200, min(int(budget), 8000))), "--depth", str(max(1, min(int(depth), 4))))

    def explain(self, name: str) -> str:
        return self._query("explain", _arg(name, "name", 200))

    def path(self, a: str, b: str) -> str:
        return self._query("path", _arg(a, "from", 200), _arg(b, "to", 200))

    def callers(self, name: str) -> str:
        return self._query("callers", _arg(name, "name", 200))

    def callees(self, name: str) -> str:
        return self._query("callees", _arg(name, "name", 200))

    def outline(self, file: str) -> str:
        return self._query("outline", _arg(file, "file", 300))

    def affected(self, name: str) -> str:
        return self._query("affected", _arg(name, "name", 200))

    def context(self, text: str, budget: int = 6000) -> str:
        """Graph excerpt relevant to some free text (e.g. PRDs): queried with its headings."""
        heads = [re.sub(r"^#+\s*", "", l).strip() for l in text.splitlines() if l.lstrip().startswith("#")]
        question = " ".join(h for h in heads if h)[:600] or " ".join(text.split())[:600]
        return self.query(question or "overview", budget=budget)
