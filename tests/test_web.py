"""The web server, both engines (docs/TEMPORAL_PLAN.md, phase 6). The server runs in the test process on a free
port. Local engine: fake model. Temporal engine: a real Temporal development server and a worker thread."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from coding_agent import web
from coding_agent.durable.events import EventLog
from coding_agent.store import RunStore
from helpers_durable import FakeModel, WorkerThread, new_queue, prd_script
from test_store import status_error

pytestmark = pytest.mark.usefixtures("plain_agents")
ALL = ["product_architect", "backend", "frontend", "data_modelling", "orchestrator"]


def scripts(**changes):
    base = {name: prd_script(name) for name in ALL}
    base.update(changes)
    return base


class Site:
    """The web server on a free port, with a small client."""

    def __init__(self, app):
        self.app = app
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = web.make_handler(app, self.port)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return json.loads(r.read())

    def post(self, path, body=None, **headers):
        request = urllib.request.Request(self.base + path, json.dumps(body or {}).encode(),
                                         {"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    def events(self, run_id, until=None, last_id=None, timeout=60):
        """Read the event stream. Stop at the first event of kind `until`, or when the server ends the stream."""
        headers = {"Last-Event-ID": str(last_id)} if last_id is not None else {}
        found, deadline = [], time.time() + timeout
        with urllib.request.urlopen(urllib.request.Request(f"{self.base}/api/events/{run_id}", headers=headers), timeout=timeout) as r:
            for line in r:
                if line.startswith(b"data: "):
                    found.append(json.loads(line[6:]))
                    if until and found[-1]["kind"] == until:
                        break
                if time.time() > deadline:
                    raise AssertionError("timed out. Events so far: " + str([e["kind"] for e in found][-10:]))
        return found


def wait_until(check, what, seconds=30):
    for _ in range(int(seconds * 20)):
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out: " + what)


def local_site(tmp_path, model):
    app = web.App("anthropic", None, tmp_path / "runs", ["m"], engine="local", client=model.client())
    return Site(app)


# ---- the security rules of the server ----


def test_the_page_and_the_config_are_served_and_bad_hosts_and_origins_are_refused(tmp_path):
    site = local_site(tmp_path, FakeModel())
    try:
        assert site.get("/api/config") == {"models": ["m"], "provider": "anthropic", "engine": "local", "active": None}
        assert b"Agents, live" in urllib.request.urlopen(site.base + "/").read()
        for headers in ({"Host": "evil.example:80"},):
            with pytest.raises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(urllib.request.Request(site.base + "/api/config", headers=headers))
            assert refused.value.code == 403
        assert site.post("/api/run", {"request": "x", "model": "m"}, Origin="http://evil.example")[0] == 403
        request = urllib.request.Request(site.base + "/api/run", b"{}", {"Content-Type": "text/plain"})
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request)
        assert refused.value.code == 415
        assert site.post("/api/run", {"request": "", "model": "m"})[0] == 400
        assert site.post("/api/run", {"request": "x", "model": "other"})[0] == 400
        assert site.post("/api/stop/abcdefabcdef")[0] == 404
    finally:
        site.close()


# ---- the local engine ----


def test_local_engine_runs_the_flow_and_streams_the_events_from_the_log(tmp_path):
    site = local_site(tmp_path, FakeModel(**scripts()))
    try:
        status, run = site.post("/api/run", {"request": "a todo app", "model": "m"})
        assert status == 200 and run["agents"] == ALL
        events = site.events(run["id"])
        assert events[0]["kind"] == "run_start" and events[-1] == {**events[-1], "kind": "run_done", "status": "done"}
        assert [e["i"] for e in events] == list(range(len(events)))  # numbered from 0, in order
        assert {"stage", "turn", "act", "observe", "done"} <= {e["kind"] for e in events}
        assert site.get("/api/config")["active"] is None
        # A page that connects again from event 5 gets the events after it, and only those.
        again = site.events(run["id"], last_id=4)
        assert [e["i"] for e in again] == list(range(5, len(events)))
        assert EventLog(site.app.store.events_file(run["id"])).read()[-1]["kind"] == "run_done"  # it is in the log, not in memory
    finally:
        site.close()


def test_local_engine_stops_at_no_credit_and_resume_continues_each_agent_where_it_stopped(tmp_path):
    out = status_error(402, "Your credit balance is too low")
    model = FakeModel(**scripts(backend=[prd_script("backend")[0], out, prd_script("backend")[1]],
                                frontend=[out, *prd_script("frontend")], data_modelling=[out, *prd_script("data_modelling")]))
    site = local_site(tmp_path, model)
    try:
        _, run = site.post("/api/run", {"request": "a todo app", "model": "m"})
        events = site.events(run["id"])
        assert events[-1]["kind"] == "run_done" and events[-1]["status"] == "failed"
        assert any(e["kind"] == "done" and "out of credits" in (e.get("error") or "") for e in events)
        assert model.calls("product_architect") == [1, 3]
        status, answer = site.post(f"/api/resume/{run['id']}")  # after the top-up
        assert status == 200
        wait_until(lambda: site.app.get(run["id"]).finished and site.app.get(run["id"]).log.last()["status"] == "done", "the run ends")
        assert model.calls("product_architect") == [1, 3]  # not paid for again
        assert model.calls("backend") == [1, 3, 3]  # turn 1 once. Turn 2 again, with the same messages.
        assert site.post(f"/api/retry/{run['id']}", {"agent": "backend"})[0] == 409  # the local engine has Resume
    finally:
        site.close()


def test_local_engine_marks_a_run_that_was_cut_by_a_restart_and_can_resume_it(tmp_path):
    store = RunStore(tmp_path / "runs")
    store.save_request("aaaaaaaaaaaa", {"request": "a todo app", "model": "m", "coder": False, "engine": "local", "provider": "anthropic"})
    EventLog(store.events_file("aaaaaaaaaaaa")).append({"kind": "run_start", "agents": ALL})
    model = FakeModel(**scripts())
    site = local_site(tmp_path, model)
    try:
        run = site.app.get("aaaaaaaaaaaa")
        assert run.finished and run.log.last()["kind"] == "run_done" and "Resume" in run.log.last()["error"]
        site.post("/api/resume/aaaaaaaaaaaa")
        wait_until(lambda: run.log.last()["kind"] == "run_done" and run.log.last().get("status") == "done", "the run ends")
    finally:
        site.close()


# ---- the Temporal engine ----


def temporal_site(address, tmp_path, model, queue=None, store=None):
    queue = queue or new_queue()
    store = store or RunStore(tmp_path / "runs")
    bridge = web.Bridge(address, task_queue=queue)
    app = web.App("anthropic", None, tmp_path / "runs", ["m"], engine="temporal", bridge=bridge)
    return Site(app), WorkerThread(address, store, model, queue), queue


def test_temporal_engine_runs_the_flow_with_a_worker(temporal_address, tmp_path):
    model = FakeModel(**scripts())
    site, worker, _ = temporal_site(temporal_address, tmp_path, model)
    worker.start()
    try:
        assert site.get("/api/config")["engine"] == "temporal"
        status, run = site.post("/api/run", {"request": "a todo app", "model": "m"})
        assert status == 200
        events = site.events(run["id"])
        assert events[0]["kind"] == "run_start" and events[-1]["kind"] == "run_done" and events[-1]["status"] == "done"
        assert {e["agent"] for e in events if e["kind"] == "done"} == set(ALL)
        wait_until(lambda: site.get("/api/config")["active"] is None, "the run is not active any more")
    finally:
        worker.stop()
        site.close()


def test_temporal_engine_pauses_at_no_credit_and_the_resume_button_continues(temporal_address, tmp_path):
    out = status_error(402, "Your credit balance is too low")
    model = FakeModel(**scripts(backend=[out, *prd_script("backend")]))
    site, worker, _ = temporal_site(temporal_address, tmp_path, model)
    worker.start()
    try:
        _, run = site.post("/api/run", {"request": "a todo app", "model": "m"})
        seen = site.events(run["id"], until="paused")
        assert seen[-1]["agent"] == "backend" and seen[-1]["reason"] == "out_of_credits"
        assert site.get("/api/config")["active"]["id"] == run["id"]  # still active: it waits
        status, answer = site.post(f"/api/resume/{run['id']}")
        assert (status, answer["result"]) == (200, "signal sent")
        rest = site.events(run["id"], last_id=seen[-1]["i"])
        assert rest[-1]["kind"] == "run_done" and rest[-1]["status"] == "done"
        assert "resumed" in [e["kind"] for e in rest]
    finally:
        worker.stop()
        site.close()


def test_temporal_engine_retry_and_skip_buttons(temporal_address, tmp_path):
    bad = status_error(400, "invalid request")
    model = FakeModel(**scripts(frontend=[bad, *prd_script("frontend")], data_modelling=[bad]))
    site, worker, _ = temporal_site(temporal_address, tmp_path, model)
    worker.start()
    try:
        _, run = site.post("/api/run", {"request": "a todo app", "model": "m"})
        wait_until(lambda: sum(e["kind"] == "needs_attention" for e in site.app.get(run["id"]).log.read()) == 2, "two failures")
        assert site.post(f"/api/retry/{run['id']}", {"agent": "nobody"})[0] == 400
        assert site.post(f"/api/retry/{run['id']}", {"agent": "frontend"})[0] == 200
        assert site.post(f"/api/skip/{run['id']}", {"agent": "data_modelling"})[0] == 200
        events = site.events(run["id"])
        assert events[-1]["kind"] == "run_done" and events[-1]["status"] == "done"
        assert "02_data_prd" not in str(sorted(p.name for p in site.app.store.prds_dir(run["id"]).iterdir()))
    finally:
        worker.stop()
        site.close()


def test_a_restarted_web_server_finds_the_run_that_waits_and_can_resume_it(temporal_address, tmp_path):
    """The web server is the only thing that restarts. The run waits in Temporal. The new server shows it again
    from its first event, and the Resume button of the new server works."""
    out = status_error(402, "no balance")
    model = FakeModel(**scripts(product_architect=[out, *prd_script("product_architect")]))
    first, worker, queue = temporal_site(temporal_address, tmp_path, model)
    worker.start()
    try:
        _, run = first.post("/api/run", {"request": "a todo app", "model": "m"})
        first.events(run["id"], until="paused")
        first.close()  # the web server goes away

        second, _, _ = temporal_site(temporal_address, tmp_path, model, queue=queue)
        try:
            config = second.get("/api/config")
            assert config["active"] and config["active"]["id"] == run["id"] and config["active"]["request"] == "a todo app"
            replay = second.events(run["id"], until="paused")  # from the first event
            assert replay[0]["kind"] == "run_start"
            second.post(f"/api/resume/{run['id']}")
            rest = second.events(run["id"], last_id=replay[-1]["i"])
            assert rest[-1]["kind"] == "run_done" and rest[-1]["status"] == "done"
        finally:
            second.close()
    finally:
        worker.stop()


def test_a_workflow_that_is_gone_ends_the_run_in_the_page(temporal_address, tmp_path):
    store = RunStore(tmp_path / "runs")
    store.save_request("bbbbbbbbbbbb", {"request": "x", "model": "m", "coder": False, "engine": "temporal", "provider": "anthropic"})
    EventLog(store.events_file("bbbbbbbbbbbb")).append({"kind": "run_start"})
    site, _, _ = temporal_site(temporal_address, tmp_path, FakeModel())
    try:
        run = site.app.get("bbbbbbbbbbbb")
        assert run.finished and run.log.last()["status"] == "failed"  # no workflow: do not wait for ever
    finally:
        site.close()


def test_the_page_cannot_start_a_run_when_temporal_is_not_running(tmp_path):
    bridge = web.Bridge("127.0.0.1:1")  # nothing listens here
    app = web.App("anthropic", None, tmp_path / "runs", ["m"], engine="temporal", bridge=bridge)
    site = Site(app)
    try:
        status, answer = site.post("/api/run", {"request": "x", "model": "m"})
        assert status == 503 and "Temporal" in answer["error"]
        assert site.get("/api/config")["active"] is None  # the failed start does not block the next one
    finally:
        site.close()
