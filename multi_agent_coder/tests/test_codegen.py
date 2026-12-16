import json

import pytest

from agents.coder import CoderAgent
from base import AgentError
from codegen import ast_edit as ae
from tests.test_agents import FakeLLM
from tests.test_graph import FakeGraph

SRC = '''"""Mod doc."""
import os


# keep me: comment above f
def f(x):
    return x  # trailing comment


@decorator
class C:
    """Doc."""

    def a(self):
        return """multi
line"""

    def b(self):
        pass


def g():
    pass
'''


def test_upsert_replaces_only_target_and_keeps_comments():
    out = ae.upsert_symbol(SRC, "f", "def f(x, y):\n    return x + y\n")
    assert "def f(x, y):" in out and "# keep me" in out and "trailing comment" not in out
    assert out.count("class C") == 1 and out.endswith("def g():\n    pass\n")


def test_upsert_method_replace_keeps_decorators_and_indent():
    out = ae.upsert_symbol(SRC, "C.b", "@staticmethod\ndef b():\n    return 1\n")
    assert "    @staticmethod\n    def b():\n        return 1\n" in out
    assert "return \"\"\"multi\nline\"\"\"" in out  # untouched


def test_upsert_new_method_into_class_and_multiline_string_not_reindented():
    code = 'def c(self):\n    return """x\ny"""\n'
    out = ae.upsert_symbol(SRC, "C.c", code)
    assert '    def c(self):\n        return """x\ny"""\n' in out
    assert out.index("def c") < out.index("def g")


def test_upsert_new_top_level_and_into_empty():
    assert ae.upsert_symbol(SRC, "h", "def h(): pass").endswith("\n\n\ndef h(): pass\n")
    assert ae.upsert_symbol("", "h", "def h(): pass") == "def h(): pass\n"


def test_upsert_errors():
    for sym, code in [("f", "def other(): pass"), ("f", "x = 1"), ("f", "def f(:"), ("Nope.m", "def m(): pass")]:
        with pytest.raises(ae.EditError):
            ae.upsert_symbol(SRC, sym, code)


def test_delete_symbol_collapses_gap():
    out = ae.delete_symbol(SRC, "g")
    assert "def g" not in out and "\n\n\n\n" not in out
    with pytest.raises(ae.EditError):
        ae.delete_symbol(SRC, "zzz")


def test_add_import_position_and_idempotence():
    out = ae.add_import(SRC, "import sys")
    assert out.index("import os\nimport sys\n") > 0
    assert ae.add_import(out, "import sys") == out
    assert ae.add_import(SRC, "import os") == SRC
    assert ae.add_import('"""d"""\nx = 1\n', "import os") == '"""d"""\n\nimport os\n\nx = 1\n'
    with pytest.raises(ae.EditError):
        ae.add_import(SRC, "x = 1")


def test_future_import_goes_first():
    out = ae.add_import('"""d"""\nimport os\n', "from __future__ import annotations")
    assert out.index("__future__") < out.index("import os")


# ---- agent ----

def plan(*ops, **extra):
    return json.dumps({"ops": list(ops), **extra})


@pytest.fixture
def dirs(tmp_path):
    prd, repo = tmp_path / "prd", tmp_path / "repo"
    prd.mkdir(), repo.mkdir()
    (prd / "a.md").write_text("# PRD A\nGreet users.")
    (prd / "b.md").write_text("# PRD B\nUse polite tone.")
    (repo / "app.py").write_text("import os\n\n\ndef greet(n):\n    return 'hi ' + n  # old\n")
    return prd, repo


def test_agent_edits_via_ast_and_sends_prds_and_outline(dirs):
    prd, repo = dirs
    llm = FakeLLM(plan(
        {"op": "upsert_symbol", "path": "app.py", "symbol": "greet", "code": "def greet(n):\n    return f'Hello {n}'\n"},
        {"op": "add_import", "path": "app.py", "statement": "import sys"},
        {"op": "write_file", "path": "static/x.html", "content": "<p>x</p>"},
        notes=["done"], unresolved=["a.md vs b.md tone"]))
    res = CoderAgent(llm, FakeGraph()).implement(prd, repo)
    assert res.files == ["app.py", "static/x.html"] and res.unresolved == ["a.md vs b.md tone"]
    assert (repo / "app.py").read_text() == "import os\nimport sys\n\n\ndef greet(n):\n    return f'Hello {n}'\n"
    sent = llm.calls[0][0]["content"]
    assert "=== PRD: a.md ===" in sent and "=== PRD: b.md ===" in sent and "GRAPH-EXCERPT" in sent and "knowledge graph" in sent


def test_failed_op_feeds_back_and_nothing_partial_written(dirs):
    prd, repo = dirs
    bad = plan({"op": "write_file", "path": "new.py", "content": "x = 1\n"},
               {"op": "delete_symbol", "path": "app.py", "symbol": "missing"})
    good = plan({"op": "write_file", "path": "ok.py", "content": "y = 2\n"})
    llm = FakeLLM(bad, good)
    CoderAgent(llm, FakeGraph()).implement(prd, repo)
    assert "op 1 (delete_symbol)" in llm.calls[1][-1]["content"]
    assert not (repo / "new.py").exists() and (repo / "ok.py").exists()


def test_all_attempts_fail_writes_nothing(dirs):
    prd, repo = dirs
    bad = plan({"op": "write_file", "path": "n.py", "content": "def (:"})
    with pytest.raises(AgentError):
        CoderAgent(FakeLLM(bad, bad, bad), FakeGraph()).implement(prd, repo)
    assert not (repo / "n.py").exists()


@pytest.mark.parametrize("path", ["../evil.py", "/etc/x", "a/../../b"])
def test_path_traversal_rejected(dirs, path):
    prd, repo = dirs
    with pytest.raises(AgentError):
        CoderAgent(FakeLLM(*[plan({"op": "write_file", "path": path, "content": "x"})] * 3), FakeGraph()).implement(prd, repo)


def test_empty_plan_rejected_unless_unresolved(dirs):
    prd, repo = dirs
    assert CoderAgent(FakeLLM(plan(unresolved=["conflict"])), FakeGraph()).implement(prd, repo).files == []
    with pytest.raises(AgentError):
        CoderAgent(FakeLLM(*[plan()] * 3), FakeGraph()).implement(prd, repo)


def test_ops_chain_on_same_file_and_missing_prds(dirs, tmp_path):
    prd, repo = dirs
    llm = FakeLLM(plan(
        {"op": "upsert_symbol", "path": "m.py", "symbol": "K", "code": "class K:\n    pass\n"},
        {"op": "upsert_symbol", "path": "m.py", "symbol": "K.go", "code": "def go(self):\n    return 1\n"}))
    CoderAgent(llm, FakeGraph()).implement(prd, repo)
    assert (repo / "m.py").read_text() == "class K:\n    pass\n\n    def go(self):\n        return 1\n"
    with pytest.raises(FileNotFoundError):
        CoderAgent(FakeLLM(), FakeGraph()).implement(tmp_path / "none", repo)
