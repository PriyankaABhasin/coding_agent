import importlib.util
import sys
import textwrap

import pytest

from agents.architect import ArchitectureSpec
from agents.backend import BackendAgent, read_project
from verify.openapi import build_request, conformance, norm, sample
from verify.repair import verify_and_repair
from verify.runner import Check, Verifier, VerifyResult

SPEC = ArchitectureSpec.from_dict({
    "name": "T", "summary": "s", "requirements": ["r"],
    "entities": [{"name": "Item", "fields": {"id": "int"}}],
    "endpoints": [{"method": "GET", "path": "/items/{item_id}", "summary": "get"},
                  {"method": "POST", "path": "/items", "summary": "make"}],
})


def test_norm_equates_param_styles():
    assert norm("/a/{id}/") == norm("/a/:x") == "/a/{}"
    assert norm("/") == "/"


def test_conformance_lists_missing_endpoints():
    doc = {"paths": {"/items/{id}": {"get": {}}, "/api/items": {"post": {}}}}
    assert conformance(SPEC.endpoints, doc) == ["POST /items"]  # a prefixed path does not count


def test_sample_values_are_valid_shapes():
    root = {"components": {"schemas": {"E": {"type": "string", "enum": ["x", "y"]}}}}
    obj = {"type": "object", "required": ["email", "when", "kind", "n"],
           "properties": {"email": {"type": "string", "format": "email"}, "when": {"type": "string", "format": "date-time"},
                          "kind": {"$ref": "#/components/schemas/E"}, "n": {"type": "integer", "minimum": 3},
                          "opt": {"type": "string"}}}
    v = sample(obj, root)
    assert "@" in v["email"] and "T" in v["when"] and v["kind"] == "x" and v["n"] >= 3 and "opt" not in v


def test_build_request_fills_path_query_and_auth():
    op = {"parameters": [{"in": "path", "name": "id", "schema": {"type": "integer"}},
                         {"in": "query", "name": "q", "required": True, "schema": {"type": "string"}},
                         {"in": "query", "name": "skip", "schema": {"type": "string"}}],
          "requestBody": {"content": {"application/json": {"schema": {"type": "object", "required": ["a"],
                                                                      "properties": {"a": {"type": "string"}}}}}}}
    url, query, body, hdrs = build_request("/x/{id}", op, {}, {"X-API-Key": "k"})
    assert "{" not in url and list(query) == ["q"] and "a" in body and hdrs == {"X-API-Key": "k"}


def test_report_shows_failures_and_server_errors():
    r = VerifyResult([Check("import", True), Check("boot", False, "exited")],
                     "INFO ok\nTraceback (most recent call last):\n  File x\nValueError: boom\n")
    assert not r.ok
    text = r.report()
    assert "PASS import" in text and "FAIL boot" in text and "ValueError: boom" in text


class FakeAgent:
    run_info = {"entrypoint": "a:b"}

    def __init__(self):
        self.repairs = []

    def repair(self, spec, project, report):
        self.repairs.append(report)
        return ["f.py"]


def fake_verifier(*oks):
    seq, calls = list(oks), []

    def verify(project, spec, run):
        calls.append(run)
        ok = seq.pop(0)
        return VerifyResult([Check("smoke", ok, "" if ok else "boom")])
    verify.calls = calls
    return verify


def test_repair_loop_stops_when_green():
    agent, v = FakeAgent(), fake_verifier(False, True)
    res, reports = verify_and_repair(agent, SPEC, "p", rounds=3, verify=v, log=lambda m: None)
    assert res.ok and len(agent.repairs) == 1 and "boom" in agent.repairs[0] and len(reports) == 2
    assert v.calls[0] == {"entrypoint": "a:b"}


def test_repair_loop_is_bounded_and_reports_failure():
    agent, v = FakeAgent(), fake_verifier(False, False, False)
    res, reports = verify_and_repair(agent, SPEC, "p", rounds=2, verify=v, log=lambda m: None)
    assert not res.ok and len(agent.repairs) == 2 and len(reports) == 3


def test_no_repair_when_rounds_zero():
    agent = FakeAgent()
    res, _ = verify_and_repair(agent, SPEC, "p", rounds=0, verify=fake_verifier(False), log=lambda m: None)
    assert not res.ok and not agent.repairs


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, messages):
        self.calls.append((system, messages))
        return self.replies.pop(0)


def test_backend_repair_rewrites_only_returned_files_and_sees_failures(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.py").write_text("x = 1\n")
    (tmp_path / "app/b.py").write_text("y = 1\n")
    llm = FakeLLM('{"files": [{"path": "app/a.py", "content": "x = 2\\n"}], "run": {"entrypoint": "app.a:app"}}')
    agent = BackendAgent(llm)
    assert agent.repair(SPEC, tmp_path, "FAIL boot: kaboom") == ["app/a.py"]
    system, messages = llm.calls[0]
    assert "kaboom" in messages[0]["content"] and "y = 1" in messages[0]["content"] and "ROOT CAUSES" in system
    assert (tmp_path / "app/a.py").read_text() == "x = 2\n" and (tmp_path / "app/b.py").read_text() == "y = 1\n"
    assert agent.run_info == {"entrypoint": "app.a:app"}


def test_backend_rejects_bad_run_entrypoint():
    agent = BackendAgent(FakeLLM(*['{"files": [{"path": "a.py", "content": "x=1"}], "run": {"entrypoint": "nope"}}'] * 3))
    with pytest.raises(Exception):
        agent.build(SPEC, "/tmp/never-written")


def test_read_project_skips_junk(tmp_path):
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__/x.py").write_text("junk")
    (tmp_path / "keep.py").write_text("ok")
    (tmp_path / "d.db").write_bytes(b"\x00")
    assert read_project(tmp_path) == {"keep.py": "ok"}


def test_missing_requirements_fails_fast(tmp_path):
    res = Verifier(work_dir=tmp_path / "w")(tmp_path, SPEC, None)
    assert not res.ok and res.checks[0].name == "requirements.txt"


HAVE_STACK = all(importlib.util.find_spec(m) for m in ("fastapi", "uvicorn"))


def _app(tmp_path, broken):
    tmp_path.mkdir(parents=True)
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n")
    (tmp_path / "main.py").write_text(textwrap.dedent(f"""
        from fastapi import FastAPI
        app = FastAPI()
        @app.get("/items/{{item_id}}")
        def get(item_id: int):
            return {{"id": item_id}}
        @app.post("/items")
        def make(body: dict):
            {"raise KeyError('x')" if broken else "return body"}
    """))
    return tmp_path


@pytest.mark.skipif(not HAVE_STACK, reason="needs fastapi and uvicorn")
def test_verifier_passes_a_healthy_app(tmp_path):
    res = Verifier(work_dir=tmp_path / "w", python=sys.executable)(_app(tmp_path / "p", False), SPEC, None)
    assert res.ok, res.report()


@pytest.mark.skipif(not HAVE_STACK, reason="needs fastapi and uvicorn")
def test_verifier_catches_5xx_and_missing_endpoint(tmp_path):
    res = Verifier(work_dir=tmp_path / "w", python=sys.executable)(_app(tmp_path / "p", True), SPEC, None)
    assert not res.ok
    assert "POST /items" in res.report() and "KeyError" in res.report()
