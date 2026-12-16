"""Tests for the agent loop with a fake client. No network and no cost."""

from types import SimpleNamespace as NS

import pytest

from coding_agent import loop
from coding_agent.agents import PROMPT_FILES, get_agent
from coding_agent.prds import PrdError, build_user_message, load_prds

USAGE = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)


def text(t):
    return NS(type="text", text=t)


def call(id_, tool_name, /, **tool_input):
    return NS(type="tool_use", id=id_, name=tool_name, input=tool_input)


def reply(content, stop="end_turn", **extra):
    return NS(content=content, stop_reason=stop, usage=USAGE, stop_details=None, **extra)


class _Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response

    def __iter__(self):
        return iter(getattr(self, "events", []))


def make_client(*responses):
    """A fake Anthropic client. Plays the responses in order. Keeps a copy of each request."""
    client = NS(responses=list(responses), requests=[])

    def stream(**kwargs):
        client.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return _Stream(client.responses.pop(0))

    client.messages = NS(stream=stream)
    return client


@pytest.fixture
def coder():
    return get_agent("coder")


def test_coder_gate_sends_orm_problem_back_then_finishes(tmp_path, coder):
    client = make_client(
        reply([call("t1", "write_file", path="app/db.py", content="import sqlalchemy\n")], "tool_use"),
        reply([text("REPORT ONE")]),
        reply([call("t2", "write_file", path="app/db.py", content="import sqlite3\n", overwrite=True)], "tool_use"),
        reply([text("REPORT TWO")]),
    )
    result = loop.run_agent(coder, "build it", tmp_path, client=client)
    assert result.status == "done" and result.turns == 4 and result.gate_rounds == 1
    assert (tmp_path / "app" / "db.py").read_text() == "import sqlite3\n"
    assert (tmp_path / "BUILD_REPORT.md").read_text() == "REPORT TWO\n"
    assert result.files_written == ["app/db.py", "BUILD_REPORT.md"]
    feedback = client.requests[2]["messages"][-1]["content"]
    assert "NO-ORM" in feedback and "app/db.py:1" in feedback
    assert result.usage["input_tokens"] == 40 and result.usage["output_tokens"] == 20


def test_gate_gives_up_after_max_rounds(tmp_path, coder):
    bad = reply([call("t1", "write_file", path="a.py", content="import peewee\n")], "tool_use")
    client = make_client(bad, reply([text("R1")]), reply([text("R2")]), reply([text("R3")]))
    result = loop.run_agent(coder, "build", tmp_path, client=client)
    assert result.status == "done" and result.gate_rounds == loop.MAX_GATE_ROUNDS
    assert (tmp_path / "BUILD_REPORT.md").read_text() == "R3\n"


def test_request_shape(tmp_path, coder):
    client = make_client(reply([text("hi")]))
    loop.run_agent(coder, "task", tmp_path, client=client)
    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["thinking"] == {"type": "adaptive"} and request["output_config"] == {"effort": "high"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert all(t["eager_input_streaming"] is True for t in request["tools"])
    names = {t["name"] for t in request["tools"]}
    assert {"read_file", "write_file", "replace_symbol", "check_constraints"} <= names
    assert "run_tests" not in names and "web_search" not in names
    assert request["system"].startswith("# Coder Agent")


def test_run_tests_tool_is_opt_in():
    assert "run_tests" in {d["name"] for d in get_agent("coder", run_tests=True).definitions()}


def test_invalid_and_unknown_tool_calls_become_error_results(tmp_path):
    spec = get_agent("backend")
    client = make_client(
        reply([call("a", "write_file", path="x.md"), call("b", "nope"), call("c", "read_file", path=5)], "tool_use"),
        reply([text("done")]),
    )
    result = loop.run_agent(spec, "go", tmp_path, client=client)
    blocks = client.requests[1]["messages"][-1]["content"]
    assert [b["tool_use_id"] for b in blocks] == ["a", "b", "c"]  # all results in one message
    assert all(b.get("is_error") for b in blocks)
    assert "missing required field 'content'" in blocks[0]["content"]
    assert "Unknown tool" in blocks[1]["content"]
    assert "must be string" in blocks[2]["content"]
    assert result.status == "done" and not (tmp_path / "x.md").exists()


def test_tools_stay_inside_the_workspace_argument(tmp_path):
    inside = tmp_path / "ws"
    client = make_client(
        reply([call("a", "write_file", path="../escape.md", content="x")], "tool_use"),
        reply([text("done")]),
    )
    loop.run_agent(get_agent("backend"), "go", inside, client=client)
    blocks = client.requests[1]["messages"][-1]["content"]
    assert blocks[0]["is_error"] and "outside the workspace" in blocks[0]["content"]
    assert not (tmp_path / "escape.md").exists()


def test_refusal_stops_the_run(tmp_path, coder):
    refused = reply([], "refusal")
    refused.stop_details = NS(category="cyber")
    result = loop.run_agent(coder, "x", tmp_path, client=make_client(refused))
    assert result.status == "refused" and "cyber" in result.error


def test_max_turns(tmp_path):
    forever = [reply([call(f"t{i}", "read_file", path=".")], "tool_use") for i in range(5)]
    result = loop.run_agent(get_agent("backend"), "x", tmp_path, client=make_client(*forever), max_turns=3)
    assert result.status == "max_turns" and result.turns == 3


def test_max_tokens_with_cut_tool_call_is_not_run(tmp_path):
    client = make_client(
        reply([call("a", "write_file", path="big.md", content="par")], "max_tokens"),
        reply([text("ok")]),
    )
    result = loop.run_agent(get_agent("backend"), "x", tmp_path, client=client)
    block = client.requests[1]["messages"][-1]["content"][0]
    assert block["is_error"] and "length limit" in block["content"]
    assert not (tmp_path / "big.md").exists() and result.status == "done"


def test_max_tokens_text_only_asks_to_continue(tmp_path):
    client = make_client(reply([text("part one")], "max_tokens"), reply([text("end")]))
    loop.run_agent(get_agent("backend"), "x", tmp_path, client=client)
    assert "Continue" in client.requests[1]["messages"][-1]["content"]


def test_validate_input():
    schema = {"properties": {"a": {"type": "integer"}, "b": {"type": "string"}}, "required": ["a"], "additionalProperties": False}
    assert loop.validate_input(schema, {"a": 1}) is None
    assert "required" in loop.validate_input(schema, {})
    assert "unknown" in loop.validate_input(schema, {"a": 1, "z": 1})
    assert "integer" in loop.validate_input(schema, {"a": True})
    assert "string" in loop.validate_input(schema, {"a": 1, "b": 2})
    assert loop.validate_input(schema, "x")


def test_every_agent_has_a_prompt_file():
    for name, file in PROMPT_FILES.items():
        spec = get_agent(name) if name != "frontend" else None
        if spec:
            assert spec.system_prompt.strip().startswith("#") and "ASD-STE100" in spec.system_prompt


def test_web_search_only_for_web_fetching_agent():
    for name in PROMPT_FILES:
        if name in ("frontend",):
            continue
        has = "web_search" in get_agent(name).tool_names
        assert has == (name == "web_fetching"), name


def test_prd_loading_puts_reconciliation_first_and_checks_size(tmp_path, monkeypatch):
    (tmp_path / "backend.md").write_text("B")
    (tmp_path / "RECONCILIATION.md").write_text("R")
    (tmp_path / "notes.txt").write_text("ignored")
    text_ = load_prds([tmp_path])
    assert text_.index("RECONCILIATION.md") < text_.index("backend.md") and "notes.txt" not in text_
    message = build_user_message("Do it.", [tmp_path])
    assert message.startswith("Do it.") and "<prd file=" in message
    with pytest.raises(PrdError):
        load_prds([tmp_path / "missing.md"])
    monkeypatch.setattr("coding_agent.prds.MAX_TOTAL_CHARS", 1)
    with pytest.raises(PrdError):
        load_prds([tmp_path])


def test_compat_mode_sends_no_claude_only_fields(tmp_path):
    from coding_agent.agents import get_agent

    client = make_client(reply([text("done")]))
    loop.run_agent(get_agent("backend"), "x", tmp_path, client=client, compat=True)
    request = client.requests[0]
    assert not {"thinking", "output_config", "cache_control"} & set(request)
    assert all("eager_input_streaming" not in t for t in request["tools"])
    client = make_client(reply([text("done")]))
    loop.run_agent(get_agent("backend"), "x", tmp_path, client=client)
    assert {"thinking", "output_config", "cache_control"} <= set(client.requests[0])


def test_text_is_relayed_as_it_streams(tmp_path):
    from types import SimpleNamespace as NS
    from coding_agent.agents import get_agent

    client = make_client(reply([text("done")]))
    real = client.messages.stream

    def stream(**kw):
        s = real(**kw)
        s.events = [NS(type="thinking", thinking="hm"), NS(type="text", text="do"), NS(type="text", text="ne"), NS(type="other")]
        return s

    client.messages.stream = stream
    events = []
    loop.run_agent(get_agent("backend"), "x", tmp_path, client=client, on_event=lambda k, d: events.append((k, d)))
    deltas = [(d["channel"], d["text"]) for k, d in events if k == "delta"]
    assert ("text", "done") in deltas and ("thinking", "hm") in deltas
