import json

import pytest

from agents.architect import ArchitectAgent, ArchitectureSpec
from agents.backend import BackendAgent
from base import AgentError, extract_json


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, messages):
        self.calls.append(list(messages))
        return self.replies.pop(0)


SPEC = {
    "name": "Todo", "summary": "s", "requirements": ["r"],
    "entities": [{"name": "Task", "fields": {"id": "int"}, "relations": ["User: many-to-one"]},
                 {"name": "User", "fields": {"id": "int"}}],
    "endpoints": [{"method": "get", "path": "/tasks", "summary": "list"}],
}


def spec():
    return ArchitectureSpec.from_dict(SPEC)


def test_extract_json_fenced():
    assert extract_json('hi ```json\n{"a": 1}\n``` bye') == {"a": 1}


def test_architect_happy_path_and_markdown():
    s = ArchitectAgent(FakeLLM("```json\n" + json.dumps(SPEC) + "\n```")).design("brief")
    assert s.endpoints[0].method == "GET" and "# Todo" in s.to_markdown()


def test_architect_retries_with_feedback():
    bad = dict(SPEC, endpoints=[{"method": "FETCH", "path": "/x", "summary": "s"}])
    llm = FakeLLM(json.dumps(bad), json.dumps(SPEC))
    ArchitectAgent(llm).design("brief")
    assert "bad method" in llm.calls[1][-1]["content"]


def test_architect_rejects_unknown_relation_and_gives_up():
    bad = dict(SPEC, entities=[{"name": "A", "fields": {}, "relations": ["Ghost: one"]}])
    with pytest.raises(AgentError):
        ArchitectAgent(FakeLLM(*[json.dumps(bad)] * 3)).design("b")


def files(*pairs):
    return json.dumps({"files": [{"path": p, "content": c} for p, c in pairs]})


def test_backend_writes_files(tmp_path):
    llm = FakeLLM(files(("app/main.py", "x = 1\n"), ("README.md", "hi")))
    written = BackendAgent(llm).build(spec(), tmp_path)
    assert written == ["README.md", "app/main.py"]
    assert (tmp_path / "app/main.py").read_text() == "x = 1\n"


@pytest.mark.parametrize("path", ["../evil.py", "/etc/x.py", "a/../../b.py"])
def test_backend_rejects_path_traversal(tmp_path, path):
    with pytest.raises(AgentError):
        BackendAgent(FakeLLM(*[files((path, "x=1"))] * 3)).build(spec(), tmp_path)
    assert not (tmp_path.parent / "evil.py").exists()


def test_backend_repairs_syntax_error_and_orm(tmp_path):
    llm = FakeLLM(files(("a.py", "def (:")), files(("a.py", "import sqlalchemy")),
                  files(("a.py", "import sqlite3\n")))
    BackendAgent(llm).build(spec(), tmp_path)
    assert "syntax error" in llm.calls[1][-1]["content"]
    assert "ORM" in llm.calls[2][-1]["content"]
    assert (tmp_path / "a.py").read_text() == "import sqlite3\n"


def test_stack_list_is_joined_and_bad_stack_rejected():
    assert ArchitectureSpec.from_dict(dict(SPEC, stack=["Python", "PostgreSQL"])).stack == "Python + PostgreSQL"
    assert ArchitectureSpec.from_dict(SPEC).stack == "Python 3.11 + FastAPI"
    with pytest.raises(ValueError, match="stack"):
        ArchitectureSpec.from_dict(dict(SPEC, stack=5))
