"""Tests for reviewer/agent.py and reviewer/agent_prompt.py, with a scripted fake chat (no network)."""

import json

import pytest

from reviewer.agent import AgentError, review_function, split_functions
from reviewer.agent_prompt import parse_answer, system_prompt
from reviewer.llm import ChatResult
from reviewer.schemas import ContractError, FunctionInput

SRC = 'KEY = "abc123"\n\ndef get(uid):\n    q = "SELECT * FROM t WHERE id=" + uid\n    return db.run(q)\n'
FN = FunctionInput("app.py", "get", 3, 5, "\n".join(SRC.splitlines()[2:5]))
GOOD = json.dumps({"file": "app.py", "name": "get", "vulnerabilities": [{"kind": "sql_injection", "lines": [4]}]})


def scripted(*replies):
    """A chat() that returns the given ChatResults in order, recording what it was sent."""
    sent = []
    queue = list(replies)

    def chat(messages, **kw):
        sent.append([dict(m) for m in messages])
        return queue.pop(0)
    chat.sent = sent
    return chat


def text(t):
    return ChatResult(t, "m", "stop", 1, 1)


def test_split_finds_functions_and_module_code():
    fns = split_functions("app.py", SRC)
    assert [(f.name, f.start_line, f.end_line) for f in fns] == [("<module>", 1, 1), ("get", 3, 5)]


def test_system_prompt_has_contract_and_skill():
    p = system_prompt()
    assert "vulnerabilities" in p and "sql_injection" in p and "Injection" in p


@pytest.mark.parametrize("bad,fragment", [
    ("I found SQL injection.", "one JSON object"),
    ("{not json}", "not valid JSON"),
    ('{"file": "app.py", "name": "get", "vulnerabilities": [{"kind": "vibes", "lines": [4]}]}', "kind"),
    ('{"file": "app.py", "name": "get", "vulnerabilities": [{"kind": "xss", "lines": [99]}]}', "outside"),
    ('{"file": "app.py", "name": "other", "vulnerabilities": []}', "answers"),
])
def test_parser_rejects_malformed(bad, fragment):
    with pytest.raises(ContractError, match=fragment):
        parse_answer(bad, FN)


def test_parser_accepts_fenced_json():
    assert parse_answer(f"```json\n{GOOD}\n```", FN).vulnerabilities[0].lines == [4]


def test_loop_runs_tool_then_answers(tmp_path):
    (tmp_path / "app.py").write_text(SRC)
    call = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "app.py"}'}}
    chat = scripted(ChatResult("", "m", "tool_calls", 1, 1, (call,)), text(GOOD))
    run = review_function(tmp_path, FN, chat=chat)
    assert run.tool_calls == 1 and run.report.vulnerabilities[0].kind == "sql_injection"
    tool_msg = chat.sent[1][-1]
    assert tool_msg["role"] == "tool" and "KEY" in tool_msg["content"]


def test_write_tool_is_refused(tmp_path):
    call = {"id": "c1", "function": {"name": "write_file", "arguments": '{"path": "x", "content": "y"}'}}
    chat = scripted(ChatResult("", "m", "tool_calls", 1, 1, (call,)), text(GOOD))
    review_function(tmp_path, FN, chat=chat)
    assert "not available" in chat.sent[1][-1]["content"] and not (tmp_path / "x").exists()


def test_one_repair_then_success_and_then_failure(tmp_path):
    ok = review_function(tmp_path, FN, chat=scripted(text("oops"), text(GOOD)))
    assert ok.report.vulnerabilities
    with pytest.raises(AgentError, match="after repair"):
        review_function(tmp_path, FN, chat=scripted(text("oops"), text("still oops")))
