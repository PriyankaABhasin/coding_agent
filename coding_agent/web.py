"""A one-page website that shows the agents work live.

    temporal server start-dev                                   # the Temporal server (default engine)
    python -m coding_agent.worker --runs-dir runs --env-file .env
    python -m coding_agent.web --runs-dir runs                  # then open http://127.0.0.1:8765

    python -m coding_agent.web --engine local --env-file .env   # no Temporal: the agents run in this process

The page has a chat box. A request starts the whole flow (see pipeline.py for the local engine and
durable/workflows.py for the Temporal engine). Every event of every agent goes to a log file in the
run store. The server streams that file to the page with server-sent events, so a page that is
closed and opened again, or a server that is started again, shows the same run from its first event.

Engine "temporal" (default): the web server only starts the workflow and sends signals (Resume, Retry,
Skip, Stop). The worker runs the agents. A run goes on if the web server or the worker stops.
Engine "local": the agents run in threads of this process. Each agent saves its state after every
turn, so Resume starts the flow again and the agents continue from their last turn.

It listens on 127.0.0.1 only. The API key stays on the server (or the worker). One run at a time.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import pipeline, providers
from .durable.events import EventLog
from .store import RunStore

STATIC = Path(__file__).parent / "web_static" / "index.html"
MAX_BODY_BYTES = 20_000
ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")
POLL_SECONDS = 0.25
ENGINES = ("temporal", "local")


class Run:
    """One run. Its events are in the log file of the run store, so they survive a restart."""

    def __init__(self, store: RunStore, run_id: str, request: str, agents: list[str], model: str, coder: bool):
        self.id, self.request, self.agents, self.model, self.coder = run_id, request, agents, model, coder
        self.log = EventLog(store.events_file(run_id))
        self.finished = False
        self.cancel = threading.Event()  # local engine only

    def emit(self, event: dict[str, Any]) -> None:
        self.log.append(event)
        if event.get("kind") == "run_done":
            self.finished = True

    def finish(self, status: str, error: str | None = None) -> None:
        self.emit({"kind": "run_done", "status": status, "error": error, "t": time.time()})


class Bridge:
    """The Temporal client, for the threads of the web server. It runs an asyncio loop in its own thread."""

    def __init__(self, address: str, namespace: str = "default", task_queue: str | None = None):
        from .durable.activities import TASK_QUEUE

        self.address, self.namespace, self.task_queue = address, namespace, task_queue or TASK_QUEUE
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="temporal-bridge").start()
        self._client: Any = None

    def call(self, coroutine: Any, timeout: float = 30) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def spawn(self, coroutine: Any) -> None:
        asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    async def client(self) -> Any:
        if self._client is None:
            from temporalio.client import Client

            self._client = await Client.connect(self.address, namespace=self.namespace)
        return self._client

    @staticmethod
    def workflow_id(run_id: str) -> str:
        return f"run-{run_id}"


class App:
    def __init__(self, provider: str, env_file: str | None, base_dir: Path, models: list[str], *,
                 engine: str = "temporal", client: Any = None, bridge: Bridge | None = None):
        if engine not in ENGINES:
            raise ValueError(f"unknown engine '{engine}'.")
        self.provider, self.models, self.engine = provider, models, engine
        self.store = RunStore(base_dir)
        self.bridge = bridge
        # Only the local engine calls the model from this process. With Temporal, the worker holds the key.
        self.client = client if client is not None else (providers.make_client(provider, env_file) if engine == "local" else None)
        self.runs: dict[str, Run] = {}
        self.lock = threading.Lock()
        self.recover()

    # ---- runs ----

    def active(self) -> Run | None:
        return next((r for r in self.runs.values() if not r.finished), None)

    def get(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)

    def _make(self, run_id: str, request: str, model: str, coder: bool) -> Run:
        run = Run(self.store, run_id, request, pipeline.planned_agents(coder), model, coder)
        self.runs[run_id] = run
        return run

    def start(self, request: str, model: str, include_coder: bool) -> Run:
        with self.lock:
            if self.active():
                raise RuntimeError("a run is already active")
            run_id = uuid.uuid4().hex[:12]
            self.store.save_request(run_id, {"request": request, "model": model, "coder": include_coder,
                                             "engine": self.engine, "provider": self.provider})
            run = self._make(run_id, request, model, include_coder)
        if self.engine == "temporal":
            self._start_workflow(run)
        else:
            self._start_thread(run, first=True)
        return run

    # ---- engine: local ----

    def _start_thread(self, run: Run, first: bool) -> None:
        run.cancel.clear()
        run.finished = False
        threading.Thread(target=self._work, args=(run, first), daemon=True).start()

    def _work(self, run: Run, first: bool) -> None:
        run.emit({"kind": "run_start" if first else "run_resume", "request": run.request, "agents": run.agents,
                  "model": run.model, "t": time.time()})
        try:
            status = pipeline.run_pipeline(
                run.request, self.store.run_dir(run.id), client=self.client,
                model=providers.resolve_model(self.provider, run.model), compat=self.provider != "anthropic",
                include_coder=run.coder, emit=run.emit, cancel=run.cancel, store=self.store, run_id=run.id)
            run.finish(status)
        except Exception as error:
            run.finish("failed", f"{type(error).__name__}: {error}"[:300])

    # ---- engine: temporal ----

    def _start_workflow(self, run: Run) -> None:
        from .durable.workflows import RunInput, RunWorkflow

        bridge = self.bridge
        assert bridge is not None
        compat = self.provider != "anthropic"
        model = providers.resolve_model(self.provider, run.model)

        async def start() -> Any:
            client = await bridge.client()
            return await client.start_workflow(
                RunWorkflow.run, RunInput(run.id, run.request, model, compat, run.coder),
                id=bridge.workflow_id(run.id), task_queue=bridge.task_queue)

        try:
            handle = bridge.call(start())
        except Exception as error:  # the server is not running, for example
            run.finish("failed", f"cannot start the workflow: {type(error).__name__}: {error}"[:300])
            raise RuntimeError(f"cannot reach Temporal at {bridge.address}") from error
        bridge.spawn(self._follow(run, handle))

    async def _follow(self, run: Run, handle: Any) -> None:
        """Wait for the workflow to end. The workflow writes run_done itself. If it ended another way
        (it failed, or it was terminated), write run_done here, so the page does not wait for ever."""
        try:
            await handle.result()
            error = None
        except Exception as failure:
            cause = getattr(failure, "cause", None) or failure
            error = f"the workflow ended with an error: {getattr(cause, 'message', None) or cause}"[:300]
        if not run.finished:
            last = run.log.last()
            if error or not last or last.get("kind") != "run_done":
                run.finish("failed" if error else "done", error)
            else:
                run.finished = True

    def signal(self, run: Run, name: str, *args: str) -> None:
        from .durable.workflows import RunWorkflow

        method = {"resume": RunWorkflow.resume, "stop": RunWorkflow.stop,
                  "retry": RunWorkflow.retry_agent, "skip": RunWorkflow.skip_agent}[name]
        bridge = self.bridge
        assert bridge is not None

        async def send() -> None:
            handle = (await bridge.client()).get_workflow_handle(bridge.workflow_id(run.id))
            await handle.signal(method, *args)

        bridge.call(send())

    # ---- the controls of the page ----

    def stop(self, run: Run) -> None:
        if self.engine == "temporal":
            self.signal(run, "stop")
        else:
            run.cancel.set()

    def resume(self, run: Run) -> str:
        """Resume after no credit. Temporal: one signal for every agent that waits. Local: the flow starts
        again on the same run, and each agent continues from its last saved turn."""
        if self.engine == "temporal":
            self.signal(run, "resume")
            return "signal sent"
        with self.lock:
            if self.active() and self.active() is not run:
                raise RuntimeError("a run is already active")
            if not run.finished:
                raise RuntimeError("this run is not stopped")
            self._start_thread(run, first=False)
        return "started again"

    def decide(self, run: Run, agent: str, decision: str) -> None:
        """Retry or Skip for a failed agent. It needs the Temporal engine: the flow waits for this choice."""
        if self.engine != "temporal":
            raise NotImplementedError("Retry and Skip need the Temporal engine. With --engine local, use Resume.")
        if agent not in run.agents:
            raise KeyError(agent)
        self.signal(run, decision, agent)

    # ---- after a restart of the web server ----

    def recover(self) -> None:
        """Load the runs of the store. A run that was in the middle of its flow is found again: with Temporal it
        goes on (the workflow does not depend on this process), so the page shows it again. A local run that
        was in the middle was stopped with the process: it is marked, and Resume can continue it."""
        for run_id in self.store.runs():
            info = self.store.load_request(run_id)
            if not info:
                continue
            run = self._make(run_id, info.get("request", ""), info.get("model", ""), bool(info.get("coder")))
            last = run.log.last()
            run.finished = bool(last and last.get("kind") == "run_done")
            if run.finished or info.get("engine") != self.engine:
                run.finished = True
                continue
            if self.engine == "temporal":
                if not self._reattach(run):
                    run.finish("failed", "the workflow is not running any more.")
            else:
                run.finish("failed", "the server stopped in the middle of this run. Press Resume to continue it.")

    def _reattach(self, run: Run) -> bool:
        bridge = self.bridge
        if bridge is None:
            return False

        async def find() -> Any:
            handle = (await bridge.client()).get_workflow_handle(bridge.workflow_id(run.id))
            description = await handle.describe()
            return handle if description.status.name == "RUNNING" else None

        try:
            handle = bridge.call(find())
        except Exception:
            return False
        if handle is None:
            return False
        bridge.spawn(self._follow(run, handle))
        return True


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
                return self._json(200, {
                    "models": app.models, "provider": app.provider, "engine": app.engine,
                    "active": {"id": active.id, "agents": active.agents, "request": active.request, "model": active.model} if active else None})
            match = re.fullmatch(r"/api/events/([0-9a-f]{12})", path)
            if match and app.get(match.group(1)):
                return self._stream(app.get(match.group(1)))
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
            if not isinstance(body, dict):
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
                except RuntimeError as error:
                    if "already active" in str(error):
                        return self._json(409, {"error": "a run is already active"})
                    return self._json(503, {"error": str(error)})
                return self._json(200, {"id": run.id, "agents": run.agents})
            match = re.fullmatch(r"/api/(stop|resume|retry|skip)/([0-9a-f]{12})", self.path)
            run = app.get(match.group(2)) if match else None
            if not match or run is None:
                return self._json(404, {"error": "not found"})
            action = match.group(1)
            try:
                if action == "stop":
                    app.stop(run)
                elif action == "resume":
                    return self._json(200, {"ok": True, "result": app.resume(run)})
                else:
                    agent = str(body.get("agent", ""))
                    app.decide(run, agent, action)
            except NotImplementedError as error:
                return self._json(409, {"error": str(error)})
            except KeyError:
                return self._json(400, {"error": "unknown agent"})
            except RuntimeError as error:
                return self._json(409, {"error": str(error)})
            except Exception as error:  # for example: Temporal cannot be reached
                return self._json(503, {"error": f"{type(error).__name__}: {error}"[:300]})
            self._json(200, {"ok": True})

        def _stream(self, run: Run) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                last_id = int(self.headers.get("Last-Event-ID", "-1"))
            except ValueError:
                last_id = -1
            offset, number = run.log.seek_after(last_id)
            quiet_since = time.monotonic()
            try:
                while True:
                    events, offset, number = run.log.read_from(offset, number)
                    for event in events:
                        self.wfile.write(f"id: {event['i']}\ndata: {json.dumps(event)}\n\n".encode())
                    if events:
                        self.wfile.flush()
                        quiet_since = time.monotonic()
                    elif run.finished:
                        return
                    elif time.monotonic() - quiet_since > 15:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        quiet_since = time.monotonic()
                    if not events:
                        time.sleep(POLL_SECONDS)
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coding_agent.web", description="Live one-page view of the agents.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--engine", default="temporal", choices=ENGINES,
                        help="temporal: the worker runs the agents and a run survives a crash (needs a Temporal server and "
                             "`python -m coding_agent.worker`). local: the agents run in this process.")
    parser.add_argument("--temporal-address", default="localhost:7233")
    parser.add_argument("--provider", default="openrouter", choices=["anthropic", "openrouter"])
    parser.add_argument("--env-file", default=None, help="Read the provider key from this file if it is not in the environment.")
    parser.add_argument("--models", nargs="*", default=None, help="Models in the drop-down. Default depends on the provider.")
    parser.add_argument("--runs-dir", default=None,
                        help="The run store: each run keeps its saved states, PRDs, code and events here. The worker must use "
                             "the same directory. Default: coding_agent_runs (temporal) or a new temporary directory (local).")
    args = parser.parse_args(argv)
    models = args.models or (list(providers.OPENROUTER_MODELS) if args.provider == "openrouter" else [loop_default()])
    base = Path(args.runs_dir or ("coding_agent_runs" if args.engine == "temporal" else _temporary_dir()))
    bridge = None
    if args.engine == "temporal":
        bridge = Bridge(args.temporal_address)
        try:
            bridge.call(bridge.client(), timeout=15)
        except Exception as error:
            print(f"error: cannot reach Temporal at {args.temporal_address} ({type(error).__name__}).\n"
                  "Start it with: temporal server start-dev\nOr run the agents in this process with: --engine local")
            return 2
    try:
        app = App(args.provider, args.env_file, base, models, engine=args.engine, bridge=bridge)
    except providers.ProviderError as error:
        print(f"error: {error}")
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app, args.port))
    server.daemon_threads = True
    where = f"Temporal {args.temporal_address}" if args.engine == "temporal" else "in this process"
    print(f"Open http://127.0.0.1:{args.port}   (engine {args.engine}, {where}; provider {args.provider}; runs are saved in {base.resolve()})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def _temporary_dir() -> str:
    import tempfile

    return tempfile.mkdtemp(prefix="coding_agent_web_")


def loop_default() -> str:
    from .loop import DEFAULT_MODEL

    return DEFAULT_MODEL


if __name__ == "__main__":
    raise SystemExit(main())
