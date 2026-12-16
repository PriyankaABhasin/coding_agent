"""A one-page website that shows the agents work live.

    python -m coding_agent.web --env-file .env          # then open http://127.0.0.1:8765

The page has a chat box. A request starts the whole flow (see pipeline.py). The server streams each
event of each agent to the page with server-sent events: which agent runs, and for each turn the
plan, the tool call (act), and the tool result (observe). The server uses only the standard library.

It listens on 127.0.0.1 only. The API key stays on the server. One run at a time.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import pipeline, providers

STATIC = Path(__file__).parent / "web_static" / "index.html"
MAX_BODY_BYTES = 20_000
ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")


class Run:
    def __init__(self, run_id: str, request: str, agents: list[str], model: str):
        self.id = run_id
        self.request = request
        self.agents = agents
        self.model = model
        self.events: list[dict[str, Any]] = []
        self.finished = False
        self.cancel = threading.Event()
        self.cond = threading.Condition()

    def emit(self, event: dict[str, Any]) -> None:
        with self.cond:
            event["i"] = len(self.events)
            self.events.append(event)
            self.cond.notify_all()

    def finish(self, status: str, error: str | None = None) -> None:
        self.emit({"kind": "run_done", "status": status, "error": error, "t": time.time()})
        with self.cond:
            self.finished = True
            self.cond.notify_all()


class App:
    def __init__(self, provider: str, env_file: str | None, base_dir: Path, models: list[str]):
        self.provider = provider
        self.models = models
        self.base_dir = base_dir
        self.client = providers.make_client(provider, env_file)  # raises ProviderError if the key is missing
        self.runs: dict[str, Run] = {}
        self.lock = threading.Lock()

    def active(self) -> Run | None:
        return next((r for r in self.runs.values() if not r.finished), None)

    def start(self, request: str, model: str, include_coder: bool) -> Run:
        with self.lock:
            if self.active():
                raise RuntimeError("a run is already active")
            run = Run(uuid.uuid4().hex[:12], request, pipeline.planned_agents(include_coder), model)
            self.runs[run.id] = run
        threading.Thread(target=self._work, args=(run, include_coder), daemon=True).start()
        return run

    def _work(self, run: Run, include_coder: bool) -> None:
        run.emit({"kind": "run_start", "request": run.request, "agents": run.agents, "model": run.model, "t": time.time()})
        try:
            status = pipeline.run_pipeline(
                run.request, self.base_dir / run.id, client=self.client,
                model=providers.resolve_model(self.provider, run.model), compat=self.provider != "anthropic",
                include_coder=include_coder, emit=run.emit, cancel=run.cancel,
            )
            run.finish(status)
        except Exception as error:
            run.finish("failed", f"{type(error).__name__}: {error}"[:300])


def make_handler(app: App, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "agent-live"

        def log_message(self, *args):  # quiet
            pass

        def _host_ok(self) -> bool:  # blocks DNS-rebinding
            return self.headers.get("Host", "") in allowed_hosts

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: Any) -> None:
            self._send(code, json.dumps(data).encode())

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "bad host"})
            path = self.path.split("?")[0]
            if path == "/":
                return self._send(200, STATIC.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/config":
                active = app.active()
                return self._json(200, {"models": app.models, "provider": app.provider, "active": active.id if active else None})
            match = re.fullmatch(r"/api/events/([0-9a-f]{12})", path)
            if match and match.group(1) in app.runs:
                return self._stream(app.runs[match.group(1)])
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                return self._json(403, {"error": "bad host"})
            origin = self.headers.get("Origin")
            if origin and origin.removeprefix("http://") not in allowed_hosts:
                return self._json(403, {"error": "bad origin"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self._json(415, {"error": "send JSON"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                return self._json(413, {"error": "too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json(400, {"error": "bad JSON"})
            if self.path == "/api/run":
                request = str(body.get("request", "")).strip()
                model = str(body.get("model", ""))
                if not request or len(request) > pipeline.MAX_REQUEST_CHARS:
                    return self._json(400, {"error": f"write a request of 1 to {pipeline.MAX_REQUEST_CHARS} characters"})
                if model not in app.models:
                    return self._json(400, {"error": "unknown model"})
                try:
                    run = app.start(request, model, bool(body.get("coder")))
                except RuntimeError:
                    return self._json(409, {"error": "a run is already active"})
                return self._json(200, {"id": run.id, "agents": run.agents})
            match = re.fullmatch(r"/api/stop/([0-9a-f]{12})", self.path)
            if match and match.group(1) in app.runs:
                app.runs[match.group(1)].cancel.set()
                return self._json(200, {"ok": True})
            self._json(404, {"error": "not found"})

        def _stream(self, run: Run) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            sent = int(self.headers.get("Last-Event-ID", "-1")) + 1
            try:
                while True:
                    with run.cond:
                        while sent >= len(run.events) and not run.finished:
                            if not run.cond.wait(timeout=15):
                                break
                        batch = run.events[sent:]
                        done = run.finished and sent + len(batch) >= len(run.events)
                    if not batch:
                        if done:
                            return
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        continue
                    for event in batch:
                        self.wfile.write(f"id: {event['i']}\ndata: {json.dumps(event)}\n\n".encode())
                    self.wfile.flush()
                    sent += len(batch)
                    if done:
                        return
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coding_agent.web", description="Live one-page view of the agents.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--provider", default="openrouter", choices=["anthropic", "openrouter"])
    parser.add_argument("--env-file", default=None, help="Read the provider key from this file if it is not in the environment.")
    parser.add_argument("--models", nargs="*", default=None, help="Models in the drop-down. Default depends on the provider.")
    parser.add_argument("--runs-dir", default=None, help="Where each run writes its PRDs and code. Default: a new temporary directory.")
    args = parser.parse_args(argv)
    models = args.models or (list(providers.OPENROUTER_MODELS) if args.provider == "openrouter" else [loop_default()])
    base = Path(args.runs_dir or tempfile.mkdtemp(prefix="coding_agent_web_"))
    try:
        app = App(args.provider, args.env_file, base, models)
    except providers.ProviderError as error:
        print(f"error: {error}")
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app, args.port))
    server.daemon_threads = True
    print(f"Open http://127.0.0.1:{args.port}   (provider {args.provider}; runs are saved in {base})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def loop_default() -> str:
    from .loop import DEFAULT_MODEL

    return DEFAULT_MODEL


if __name__ == "__main__":
    raise SystemExit(main())
