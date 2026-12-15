"""Tests for reviewer/tool_specs.py and reviewer/invoke.py."""

import json

import pytest

from reviewer.invoke import invoke, invoke_json
from reviewer.tool_specs import SPECS


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app.py").write_text("import os\nos.system(cmd)\n")
    return tmp_path


def test_every_spec_has_all_four_parts():
    for spec in SPECS.values():
        assert spec.about and spec.when and spec.output and spec.input_schema["type"] == "object"
        text = spec.description()
        assert "Use when:" in text and "Returns (data):" in text
        assert spec.to_api()["input_schema"] == spec.to_openai()["function"]["parameters"]


def test_read_returns_data_contract(root):
    r = invoke(root, "read_file", {"path": "app.py", "start": 2})
    assert r.ok and r.data == {"text": "2: os.system(cmd)"}


def test_search_returns_matches_contract(root):
    r = invoke(root, "search_text", {"query": "os.system"})
    assert r.data == {"matches": [{"path": "app.py", "line": 2, "text": "os.system(cmd)"}]}


def test_write_edit_find_run(root):
    assert invoke(root, "write_file", {"path": "n.txt", "content": "a"}).ok
    assert invoke(root, "edit_file", {"path": "n.txt", "old": "a", "new": "b"}).ok
    assert "n.txt" in invoke(root, "find_files", {}).data["files"]
    r = invoke(root, "run_command", {"argv": ["python", "-c", "print(1)"]})
    assert r.data["returncode"] == 0 and r.data["output"].strip() == "1"


@pytest.mark.parametrize("name,args,fragment", [
    ("nope", {}, "unknown tool"),
    ("read_file", {}, "missing required"),
    ("read_file", {"path": "app.py", "extra": 1}, "unknown argument"),
    ("read_file", {"path": "app.py", "start": "1"}, "must be integer"),
    ("read_file", {"path": "app.py", "start": True}, "must be integer"),
    ("run_command", {"argv": "ls"}, "must be array"),
    ("read_file", {"path": "../x"}, "outside the workspace"),
    ("run_command", {"argv": ["curl", "x"]}, "not allowed"),
])
def test_failures_become_ok_false_never_raise(root, name, args, fragment):
    r = invoke(root, name, args)
    assert not r.ok and fragment in r.error


def test_invoke_json_handles_string_args_and_garbage(root):
    ok = json.loads(invoke_json(root, "read_file", '{"path": "app.py"}'))
    assert ok["ok"] is True
    assert json.loads(invoke_json(root, "read_file", "{not json"))["ok"] is False
