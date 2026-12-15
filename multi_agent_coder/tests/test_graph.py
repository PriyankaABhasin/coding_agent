import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

from agents.coder import CoderAgent
from codegraph import CodeGraph, GraphError
from tests.test_agents import FakeLLM
from tools import default_registry


class FakeGraph:
    def __init__(self, files=True):
        self.files, self.contexts = files, []

    def has_files(self):
        return self.files

    def context(self, text):
        self.contexts.append(text)
        return "GRAPH-EXCERPT"


def fake_runner(calls, rc=0, out="OUT", make_graph=True):
    def run(args, cwd):
        calls.append(args)
        if "update" in args and make_graph:
            (Path(cwd) / "graphify-out").mkdir(exist_ok=True)
            (Path(cwd) / "graphify-out" / "graph.json").write_text("{}")
        return subprocess.CompletedProcess(args, rc, out, "boom" if rc else "")
    return run


@pytest.fixture(autouse=True)
def _cmd(monkeypatch):
    monkeypatch.setenv("MAC_GRAPHIFY", "graphify")  # no real graphify needed for the fake-runner tests


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    return tmp_path


def updates(calls):
    return [c for c in calls if "update" in c]


def test_builds_once_then_reuses_until_files_change(repo):
    calls = []
    g = CodeGraph(repo, fake_runner(calls))
    assert g.query("what is f") == "OUT" and len(updates(calls)) == 1
    assert "--force" in updates(calls)[0]
    g.explain("f")
    assert len(updates(calls)) == 1  # fresh: not rebuilt
    (repo / "b.py").write_text("x = 1\n")  # a new file
    g.explain("f")
    assert len(updates(calls)) == 2
    (repo / "a.py").write_text("def f():\n    return 1\n")  # an edit
    g.callers("f")
    assert len(updates(calls)) == 3
    (repo / "b.py").unlink()  # a deletion
    g.affected("f")
    assert len(updates(calls)) == 4


def test_ignored_dirs_do_not_trigger_rebuilds(repo):
    calls = []
    g = CodeGraph(repo, fake_runner(calls))
    g.query("q")
    (repo / "vendor").mkdir()
    (repo / "vendor" / "x.py").write_text("y=1")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "a.pyc").write_text("z")
    g.query("q")
    assert len(updates(calls)) == 1


def test_failures_are_loud(repo, tmp_path):
    with pytest.raises(GraphError, match="update failed"):
        CodeGraph(repo, fake_runner([], rc=1)).query("q")
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.py").write_text("x=1\n")
    with pytest.raises(GraphError, match="update failed"):
        CodeGraph(other, fake_runner([], make_graph=False)).query("q")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(GraphError, match="no files"):
        CodeGraph(empty, fake_runner([])).query("q")


def test_not_installed_message(repo, monkeypatch):
    monkeypatch.delenv("MAC_GRAPHIFY")
    monkeypatch.setattr(importlib.util, "find_spec", lambda n: None)
    monkeypatch.setattr("shutil.which", lambda n: None)
    with pytest.raises(GraphError, match="not installed"):
        CodeGraph(repo, fake_runner([])).query("q")


def test_argument_validation(repo):
    g = CodeGraph(repo, fake_runner([]))
    for bad in ("", "  ", "--graph", "-x"):
        with pytest.raises(GraphError):
            g.explain(bad)
    with pytest.raises(GraphError):
        g.query("x" * 2000)


def test_find_tool_actions_and_errors(repo):
    calls = []
    reg = default_registry(str(repo), graph=CodeGraph(repo, fake_runner(calls)))
    spec = {s["name"]: s for s in reg.specs()}["find"]
    assert len(spec["description"]) > 300 and "action" in spec["input_schema"]["required"]
    assert reg.execute("find", {"action": "query", "target": "how is f used", "budget": 99999}).content == "OUT"
    assert "8000" in calls[-1]  # budget clamped
    assert reg.execute("find", {"action": "path", "target": "f", "to": "g"}).content == "OUT"
    assert "path" in calls[-1] and "g" in calls[-1]
    assert reg.execute("find", {"action": "path", "target": "f"}).is_error
    assert reg.execute("find", {"action": "rm", "target": "f"}).is_error
    r = reg.execute("find", {"action": "explain", "target": "--graph"})
    assert r.is_error and "must not start" in r.content


def test_find_tool_sees_files_written_by_write_tool(repo):
    calls = []
    reg = default_registry(str(repo), graph=CodeGraph(repo, fake_runner(calls)))
    reg.execute("find", {"action": "query", "target": "f"})
    reg.execute("write", {"path": "new.py", "content": "def g(): pass\n"})
    reg.execute("find", {"action": "query", "target": "g"})
    assert len(updates(calls)) == 2


def test_coder_uses_graph_context_and_handles_empty_repo(tmp_path):
    import json
    prd, repo = tmp_path / "prd", tmp_path / "repo"
    prd.mkdir(), repo.mkdir()
    (prd / "a.md").write_text("# Checkout\nPay.")
    plan = json.dumps({"ops": [{"op": "write_file", "path": "x.py", "content": "x=1\n"}]})
    g = FakeGraph(files=False)
    llm = FakeLLM(plan)
    CoderAgent(llm, g).implement(prd, repo)
    assert "(empty repository)" in llm.calls[0][0]["content"] and g.contexts == []
    g2, llm2 = FakeGraph(files=True), FakeLLM(plan)
    CoderAgent(llm2, g2).implement(prd, repo)
    assert "GRAPH-EXCERPT" in llm2.calls[0][0]["content"] and "# Checkout" in g2.contexts[0]


# ---- real graphify, skipped if it is not installed ----
real = pytest.mark.skipif(importlib.util.find_spec("graphify") is None, reason="graphifyy not installed")


@real
def test_real_graphify_build_query_and_auto_refresh(tmp_path, monkeypatch):
    monkeypatch.delenv("MAC_GRAPHIFY")
    (tmp_path / "shop.py").write_text("class Cart:\n    def total(self):\n        return tax(1)\n\n\ndef tax(x):\n    return x\n")
    g = CodeGraph(tmp_path)
    assert g.ensure_fresh() is True and g.ensure_fresh() is False
    assert "Cart" in g.explain("Cart") and "tax" in g.callers("tax") + g.callees("total")
    (tmp_path / "pay.py").write_text("from shop import tax\n\n\ndef pay_invoice():\n    return tax(2)\n")
    assert "pay_invoice" in g.callers("tax")  # picked up with no explicit rebuild
    (tmp_path / "pay.py").unlink()
    assert "pay_invoice" not in g.callers("tax")  # deletions too
    assert "Cart" in g.context("# Cart totals\nCompute totals.")
