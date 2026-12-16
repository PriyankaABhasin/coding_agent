"""Run a generated Python backend for real and check it: install, import, boot, spec conformance, no-5xx smoke, tests.

SECURITY: this executes model-written code and installs its dependencies from the network. The server and tests
get a minimal environment (no API keys), but there is no sandbox: run the pipeline somewhere you trust it,
or use --no-verify.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import venv
from dataclasses import dataclass, field
from pathlib import Path

from verify.openapi import METHODS, build_request, conformance

SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "COMSPEC", "PATHEXT")
ENTRY_CANDIDATES = (("app/main.py", "app.main:app"), ("main.py", "main:app"), ("src/main.py", "src.main:app"))


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class VerifyResult:
    checks: list[Check] = field(default_factory=list)
    server_log: str = ""

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def report(self) -> str:
        lines = [f"{'PASS' if c.ok else 'FAIL'} {c.name}" + (f"\n{_indent(c.detail)}" if c.detail else "") for c in self.checks]
        if not self.ok and self.server_log:
            lines.append("Server log (errors):\n" + _indent(error_lines(self.server_log)))
        return "\n".join(lines)


def _indent(t: str) -> str:
    return "\n".join("    " + l for l in t.strip().splitlines())


def error_lines(log: str, limit: int = 40) -> str:
    """The tracebacks/errors from a server log, not the access log noise."""
    lines = log.splitlines()
    keep = [i for i, l in enumerate(lines) if "Traceback" in l or "Error" in l or "ERROR" in l]
    out: list[str] = []
    for i in keep:
        out += lines[max(0, i - 0): i + 1]
    return "\n".join(dict.fromkeys(out[-limit:])) or "\n".join(lines[-limit:])


def _venv_python(d: Path) -> Path:
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _pip_env() -> dict:
    return {k: v for k, v in os.environ.items() if not any(h in k.upper() for h in SECRET_HINTS)}


def _app_env(extra: dict, home: Path) -> dict:
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env.update(HOME=str(home), TMPDIR=str(home), PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(cmd, cwd, env, timeout):
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout}s")


def _json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def _http(method: str, url: str, body=None, headers=None, timeout=15, limit=4000):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json", **(headers or {})} if data is not None else dict(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, h, method=method), timeout=timeout) as r:
            return r.status, r.read(limit).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(limit).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


class Verifier:
    """Callable(project_dir, spec, run_info) -> VerifyResult. Keeps one venv per requirements hash."""

    def __init__(self, work_dir: str | Path | None = None, python: str | None = None, install: bool = True):
        self.work = Path(work_dir or tempfile.mkdtemp(prefix="mac-verify-"))
        self.work.mkdir(parents=True, exist_ok=True)
        self.python, self.install = python, install
        self._venv_for: str | None = None

    def __call__(self, project: str | Path, spec, run: dict | None = None) -> VerifyResult:
        project, run = Path(project), run or {}
        res = VerifyResult()
        req = project / "requirements.txt"
        if not req.is_file():
            res.checks.append(Check("requirements.txt", False, "missing: the project must list its dependencies"))
            return res
        py = self._prepare_python(req, res)
        if py is None:
            return res
        runtree = self.work / "run"  # a throwaway copy, so the app's database files never touch the project
        if runtree.exists():
            shutil.rmtree(runtree)
        shutil.copytree(project, runtree, ignore=shutil.ignore_patterns("__pycache__", ".venv", "data", "*.db", "*.db-*"))
        entry = run.get("entrypoint") or next((e for f, e in ENTRY_CANDIDATES if (runtree / f).is_file()), None)
        if not entry:
            res.checks.append(Check("entrypoint", False, "no entrypoint found (looked for app/main.py, main.py, src/main.py); "
                                    "declare it in run.entrypoint as 'module:app'"))
            return res
        env = _app_env(run.get("env", {}), self.work)
        mod, attr = entry.split(":")
        imp = _run([py, "-c", "import importlib,sys;getattr(importlib.import_module(sys.argv[1]),sys.argv[2])", mod, attr],
                   runtree, env, 120)
        if imp.returncode != 0:
            res.checks.append(Check("import", False, f"importing {entry} failed:\n{(imp.stderr or imp.stdout)[-1800:]}"))
            return res
        res.checks.append(Check("import", True))
        self._with_server(py, runtree, entry, env, spec, run, res)
        if (runtree / "tests").is_dir():
            self._tests(py, runtree, env, res)
        return res

    def _prepare_python(self, req: Path, res: VerifyResult):
        if self.python or not self.install:
            return self.python or sys.executable
        digest = hashlib.sha256(req.read_bytes()).hexdigest()
        vdir = self.work / ".venv"
        py = str(_venv_python(vdir))
        if self._venv_for != digest:
            if vdir.exists():
                shutil.rmtree(vdir)
            venv.EnvBuilder(with_pip=True).create(vdir)
            out = _run([py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(req)],
                       self.work, _pip_env(), 900)
            if out.returncode != 0:
                res.checks.append(Check("install", False, f"pip install -r requirements.txt failed:\n{out.stderr[-1800:]}"))
                return None
            self._venv_for = digest
        res.checks.append(Check("install", True))
        return py

    def _with_server(self, py, tree, entry, env, spec, run, res):
        port, logf = _free_port(), self.work / "server.log"
        with open(logf, "w") as lf:
            proc = subprocess.Popen([py, "-m", "uvicorn", entry, "--host", "127.0.0.1", "--port", str(port)],
                                    cwd=tree, env=env, stdout=lf, stderr=subprocess.STDOUT)
            try:
                base, doc = f"http://127.0.0.1:{port}", None
                deadline = time.time() + 40
                while time.time() < deadline and proc.poll() is None and doc is None:
                    st, body = _http("GET", base + "/openapi.json", timeout=3, limit=5_000_000)
                    doc = _json(body) if st == 200 else None
                    time.sleep(0.4 if doc is None else 0)
                if proc.poll() is not None:
                    res.checks.append(Check("boot", False, f"server exited with code {proc.returncode} during startup"))
                    return
                if doc is None:
                    res.checks.append(Check("boot", False, "server started but /openapi.json was not served within 40s"))
                    return
                res.checks.append(Check("boot", True))
                missing = conformance(spec.endpoints, doc)
                res.checks.append(Check("spec conformance", not missing,
                                        "" if not missing else "spec endpoints the app does not serve (method path): "
                                        + "; ".join(missing) + ". Implement them at EXACTLY these paths."))
                res.checks.append(self._smoke(base, doc, run.get("headers", {})))
            finally:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        res.server_log = logf.read_text(errors="replace")

    @staticmethod
    def _smoke(base: str, doc: dict, headers: dict) -> Check:
        bad, n = [], 0
        for path, ops in doc.get("paths", {}).items():
            for method, op in ops.items():
                if method not in METHODS:
                    continue
                url, query, body, hdrs = build_request(path, op, doc, headers)
                q = "?" + urllib.parse.urlencode(query) if query else ""
                status, text = _http(method.upper(), base + url + q, body, hdrs)
                n += 1
                if status == 0 or status >= 500:
                    bad.append(f"{method.upper()} {url}{q} -> {status or 'no response'}: {text[:160]}")
        detail = f"{len(bad)} of {n} endpoints returned 5xx or crashed on a minimal valid request:\n" + "\n".join(bad) if bad else f"{n} endpoints, none returned 5xx"
        return Check("smoke (no 5xx)", not bad, detail)

    def _tests(self, py, tree, env, res):
        if not self.python:
            _run([py, "-m", "pip", "install", "-q", "pytest", "httpx"], self.work, _pip_env(), 300)
        out = _run([py, "-m", "pytest", "-q", "-x", "--tb=short", "-p", "no:warnings", "-p", "no:cacheprovider", "tests"], tree, env, 300)
        res.checks.append(Check("tests", out.returncode == 0, "" if out.returncode == 0 else (out.stdout + out.stderr)[-1800:]))
