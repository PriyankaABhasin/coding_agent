"""Knowledge-graph tools. They run graphify (github.com/Graphify-Labs/graphify) on the workspace.

graphify reads the code with a local parser. It needs no LLM and no network. It writes the graph
to <workspace>/graphify-out/. The tools here are the only way that the agents use it.

The graph is built whenever it is requested:
  - graph_build always builds it.
  - graph_find and graph_ask build it first if it is missing, or if any file of the workspace
    changed since the last build. The agent never reads an old graph.

A live watcher keeps the graph current between requests. After the first build, the tools start
`graphify.watch` for the workspace. It is a local process. It rebuilds the graph about 1 second after
a code file changes. When a request finds a changed file, it waits for the watcher (up to
WATCH_WAIT_SECONDS) and then builds the graph itself if the watcher did not. The watcher stops when
the run ends (see watching()). Set CODING_AGENT_GRAPH_WATCH=0 to turn it off.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .paths import ToolError, resolve_in_workspace, workspace_root

GRAPH_DIR = "graphify-out"
BUILD_TIMEOUT_SECONDS = 300
QUERY_TIMEOUT_SECONDS = 60
WATCH_DEBOUNCE_SECONDS = 1.0
WATCH_WAIT_SECONDS = 8.0
MAX_OUTPUT_CHARS = 20_000
MAX_NAME_CHARS = 200
IGNORED_DIRS = {".git", GRAPH_DIR, "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "dist", "build", ".coding_agent_runs"}
ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")  # nothing else, so no API key reaches graphify
NOISE_PREFIXES = ("warning: skill at", "note: rg cross-check")  # graphify notes that this project does not need

# kind -> (graphify command, takes a file, supports depth)
FIND_KINDS = {
    "definition": ("def", False, False),
    "callers": ("callers", False, True),
    "callees": ("callees", False, False),
    "importers": ("importers", None, False),  # a file path or a module name
    "tests": ("tests", False, False),
    "outline": ("outline", True, False),
    "affected": ("affected", False, True),
}
ASK_MODES = ("query", "path", "explain")

# root -> signature of the files at the last build
_BUILT: dict[Path, tuple[int, int, int]] = {}
_GRAPH_MTIME: dict[Path, int] = {}  # root -> modification time of graph.json when we last used it
_WATCHERS: dict[Path, subprocess.Popen] = {}


def _env(root: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in ENV_KEYS if key in os.environ}
    env["GRAPHIFY_OUT"] = str(root / GRAPH_DIR)
    return env


def _signature(root: Path) -> tuple[int, int, int]:
    """(file count, newest modification time, total size). It changes when a file is added, removed, or changed."""
    count = newest = total = 0
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [d for d in subdirs if d not in IGNORED_DIRS]
        for name in files:
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            count += 1
            total += info.st_size
            newest = max(newest, info.st_mtime_ns)
    return count, newest, total


_NEUTRAL_DIR: tempfile.TemporaryDirectory | None = None


def _neutral_dir() -> str:
    """An empty directory to run graphify in. Graphify starts worker processes that put the current
    directory first in the Python import path. In the workspace, a file such as networkx.py would run."""
    global _NEUTRAL_DIR
    if _NEUTRAL_DIR is None:
        _NEUTRAL_DIR = tempfile.TemporaryDirectory(prefix="coding_agent_graph_")
    return _NEUTRAL_DIR.name


def _graphify(root: Path, *args: str, timeout: int, force: bool = False) -> subprocess.CompletedProcess:
    """Run one graphify command on `root` from an empty directory. -I keeps the import path clean."""
    env = _env(root)
    if force:
        env["GRAPHIFY_FORCE"] = "1"  # let the graph shrink after code is deleted
    try:
        return subprocess.run(
            [sys.executable, "-I", "-m", "graphify", *args],
            cwd=_neutral_dir(), env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"graphify did not finish in {timeout} seconds.") from None
    except OSError as error:
        raise ToolError(f"graphify could not start: {error}") from None


def _clean(text: str) -> str:
    lines = [line for line in text.splitlines() if not line.startswith(NOISE_PREFIXES)]
    out = "\n".join(lines).strip()
    if len(out) > MAX_OUTPUT_CHARS:
        out = out[:MAX_OUTPUT_CHARS] + "\n... (output cut at the size limit. Ask a narrower question.)"
    return out


def _graph_path(root: Path) -> Path:
    return root / GRAPH_DIR / "graph.json"


def _counts(root: Path) -> str:
    try:
        data = json.loads(_graph_path(root).read_text(encoding="utf-8"))
        edges = data.get("links", data.get("edges", []))
        return f"{len(data.get('nodes', []))} nodes, {len(edges)} edges"
    except (OSError, ValueError):
        return "size unknown"


def build_graph(root: Path) -> str:
    """Build or update the graph of `root`. Return a one-line summary."""
    signature = _signature(root)
    done = _graphify(root, "update", str(root), timeout=BUILD_TIMEOUT_SECONDS, force=True)
    if done.returncode != 0 or not _graph_path(root).is_file():
        detail = _clean(done.stderr or done.stdout) or "no output"
        raise ToolError(f"the graph was not built (exit code {done.returncode}): {detail[:2000]}")
    _BUILT[root] = signature  # taken before the build, so a file that changed during the build triggers a new build
    _GRAPH_MTIME[root] = _graph_mtime(root)
    return f"Graph built: {_counts(root)}. Files: {GRAPH_DIR}/graph.json and {GRAPH_DIR}/GRAPH_REPORT.md."


def _graph_mtime(root: Path) -> int:
    try:
        return _graph_path(root).stat().st_mtime_ns
    except OSError:
        return 0


def watcher_running(root: Path) -> bool:
    process = _WATCHERS.get(root)
    return process is not None and process.poll() is None


def start_watcher(root: Path) -> bool:
    """Start `graphify.watch` for the workspace, if it is not running. Return True if it runs."""
    if os.environ.get("CODING_AGENT_GRAPH_WATCH", "1") == "0":
        return False
    if watcher_running(root):
        return True
    if not _graph_path(root).is_file():
        return False  # the watcher only updates a graph. It does not make the first one.
    try:
        log = open(root / GRAPH_DIR / "watch.log", "ab")
        process = subprocess.Popen(
            [sys.executable, "-I", "-m", "graphify.watch", str(root), "--debounce", str(WATCH_DEBOUNCE_SECONDS)],
            cwd=_neutral_dir(), env=_env(root), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,  # a Ctrl+C in the terminal does not reach it. We stop it ourselves.
        )
        log.close()
    except OSError:
        return False
    time.sleep(0.4)
    if process.poll() is not None:  # for example watchdog is not installed
        return False
    _WATCHERS[root] = process
    return True


def stop_watcher(root: Path) -> None:
    process = _WATCHERS.pop(root, None)
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()


def stop_all_watchers() -> None:
    for root in list(_WATCHERS):
        stop_watcher(root)


atexit.register(stop_all_watchers)


@contextlib.contextmanager
def watching(root: Path):
    """The watcher of `root` runs inside this block (it starts at the first graph request) and stops after it."""
    try:
        yield
    finally:
        stop_watcher(root)


def _wait_for_watcher(root: Path, signature: tuple[int, int, int]) -> bool:
    """Wait for the watcher to rebuild the graph after the last file change. Return True if it did."""
    deadline = time.monotonic() + WATCH_WAIT_SECONDS
    while time.monotonic() < deadline and watcher_running(root):
        mtime = _graph_mtime(root)
        if mtime != _GRAPH_MTIME.get(root) and mtime >= signature[1]:
            time.sleep(0.3)  # let the watcher finish writing its files
            _BUILT[root] = signature
            _GRAPH_MTIME[root] = _graph_mtime(root)
            return True
        time.sleep(0.2)
    return False


def ensure_graph(root: Path) -> bool:
    """Make the graph current. Return True if this call had to build it."""
    signature = _signature(root)
    if _graph_path(root).is_file() and _BUILT.get(root) == signature:
        return False
    if _graph_path(root).is_file() and watcher_running(root) and _wait_for_watcher(root, signature):
        return False
    build_graph(root)
    start_watcher(root)
    return True


def _name(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{label} is required and must be a non-empty string.")
    value = value.strip()
    if len(value) > MAX_NAME_CHARS or "\n" in value or "\x00" in value:
        raise ToolError(f"{label} must be one line of at most {MAX_NAME_CHARS} characters.")
    if value.startswith("-"):
        raise ToolError(f"{label} must not start with '-'.")
    return value


def _file_argument(value: str, root: Path) -> str:
    target = resolve_in_workspace(value, root)
    return str(target.relative_to(root))


def _run_query(root: Path, args: list[str]) -> str:
    done = _graphify(root, *args, timeout=QUERY_TIMEOUT_SECONDS)
    out = _clean(done.stdout)
    if done.returncode in (3, 4):  # ambiguous name, or no match: the text says what to do next
        return out or _clean(done.stderr) or "No match."
    if done.returncode != 0:
        raise ToolError(f"graph query failed (exit code {done.returncode}): {(_clean(done.stderr) or out)[:2000]}")
    return out or "No result."


def graph_build() -> str:
    root = workspace_root()
    return build_graph(root)


def graph_find(kind: str, name: str, depth: int = 1) -> str:
    if kind not in FIND_KINDS:
        raise ToolError(f"kind must be one of: {', '.join(FIND_KINDS)}.")
    command, is_file, uses_depth = FIND_KINDS[kind]
    root = workspace_root()
    name = _name(name, "name")
    if is_file or (is_file is None and ("/" in name or name.endswith(".py"))):
        name = _file_argument(name, root)
    if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 6:
        raise ToolError("depth must be a whole number from 1 to 6.")
    built = ensure_graph(root)
    args = [command, name, "--graph", str(_graph_path(root))]
    if uses_depth:
        args += ["--depth", str(depth)]
    out = _run_query(root, args)
    note = "" if kind in ("definition", "outline", "tests") else (
        "\nNote: the graph can miss uses that the code builds at run time (for example getattr, or a name in a string)."
    )
    return ("(The graph was rebuilt first.)\n" if built else "") + out + note


def graph_ask(mode: str, text: str, target: str | None = None, budget: int = 2000, depth: int = 2) -> str:
    if mode not in ASK_MODES:
        raise ToolError(f"mode must be one of: {', '.join(ASK_MODES)}.")
    root = workspace_root()
    text = _name(text, "text")
    if not isinstance(budget, int) or isinstance(budget, bool) or not 200 <= budget <= 8000:
        raise ToolError("budget must be a whole number from 200 to 8000.")
    if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 6:
        raise ToolError("depth must be a whole number from 1 to 6.")
    if mode == "path":
        args = ["path", text, _name(target, "target"), "--graph", str(_graph_path(root))]
    elif mode == "explain":
        args = ["explain", text, "--graph", str(_graph_path(root))]
    else:
        args = ["query", text, "--budget", str(budget), "--depth", str(depth), "--graph", str(_graph_path(root))]
    built = ensure_graph(root)
    return ("(The graph was rebuilt first.)\n" if built else "") + _run_query(root, args)
