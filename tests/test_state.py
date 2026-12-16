"""Tests for the saved state of a run (docs/TEMPORAL_PLAN.md, phase 1). Fake client: no network, no cost."""

import json
from types import SimpleNamespace as NS

import anthropic
import pytest

from coding_agent import cli, loop, providers
from coding_agent.agents import get_agent
from test_loop import call, make_client, reply, text


def api_down():
    """What the client raises when the API cannot be reached (the loop turns it into 'api_error')."""
    return anthropic.APIConnectionError(request=NS(method="POST", url="https://api.invalid/v1/messages"))


def client_that(*items):
    """Like make_client, but an item that is an exception is raised instead of played."""
    client = NS(items=list(items), requests=[])

    def stream(**kwargs):
        client.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        item = client.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return make_client(item).messages.stream(**kwargs)

    client.messages = NS(stream=stream)
    return client


SCRIPT = [
    reply([call("t1", "write_file", path="a.md", content="one")], "tool_use"),
    reply([call("t2", "write_file", path="b.md", content="two")], "tool_use"),
    reply([text("All done.")]),
]


def run_with_saves(tmp_path, client, **kw):
    saved = []
    result = loop.run_agent(get_agent("backend"), "go", tmp_path, client=client,
                            on_state=lambda s: saved.append(json.dumps(s.to_dict())), **kw)
    return result, saved


def test_every_state_goes_to_json_and_comes_back_the_same(tmp_path):
    _, saved = run_with_saves(tmp_path, make_client(*SCRIPT))
    assert len(saved) == 3  # after turn 1, after turn 2, and once at the end
    for text_ in saved:
        data = json.loads(text_)
        assert loop.AgentState.from_dict(data).to_dict() == data


def test_a_stopped_run_continues_and_ends_like_a_run_that_never_stopped(tmp_path):
    whole, _ = run_with_saves(tmp_path / "whole", make_client(*SCRIPT))
    # The same run, but the API is down on turn 2 (for example, no credit left).
    stopped, saved = run_with_saves(tmp_path / "split", client_that(SCRIPT[0], api_down()))
    assert stopped.status == "api_error" and stopped.turns == 1
    state = loop.AgentState.from_dict(json.loads(saved[-1]))
    assert state.turns == 1 and not state.ended  # the failed turn is not counted: it is tried again

    client = client_that(*SCRIPT[1:])  # a new process, after the top-up
    resumed = loop.run_agent(get_agent("backend"), "ignored", tmp_path / "split", client=client, state=state)
    assert (resumed.status, resumed.turns, resumed.files_written, resumed.usage, resumed.final_text) == \
        (whole.status, whole.turns, whole.files_written, whole.usage, whole.final_text)
    assert len(client.requests) == 2  # turns 2 and 3 only: turn 1 was not paid for again
    first = client.requests[0]["messages"]
    assert first[0]["content"] == "go"  # the task that the first process was given, not "ignored"
    assert first[-1]["content"][0]["tool_use_id"] == "t1"  # and the result of turn 1 is there
    assert (tmp_path / "split" / "a.md").read_text() == "one" and (tmp_path / "split" / "b.md").read_text() == "two"


def test_the_turn_limit_is_a_stop_that_can_continue_with_more_turns(tmp_path):
    first, saved = run_with_saves(tmp_path, make_client(*SCRIPT), max_turns=1)
    assert first.status == "max_turns"
    state = loop.AgentState.from_dict(json.loads(saved[-1]))
    assert not state.ended
    done = loop.run_agent(get_agent("backend"), "", tmp_path, client=make_client(*SCRIPT[1:]), state=state, max_turns=5)
    assert done.status == "done" and done.turns == 3


def test_what_the_model_returned_is_saved_with_its_thinking_signature(tmp_path):
    thinking = anthropic.types.ThinkingBlock(type="thinking", thinking="plan", signature="sig-123")
    _, saved = run_with_saves(tmp_path, make_client(
        reply([thinking, call("t1", "write_file", path="a.md", content="x")], "tool_use"), reply([text("ok")])))
    assistant = json.loads(saved[0])["messages"][1]
    assert assistant["role"] == "assistant"
    assert {"type": "thinking", "thinking": "plan", "signature": "sig-123"} in assistant["content"]
    assert assistant["content"][1]["name"] == "write_file"


def test_a_finished_run_cannot_be_continued(tmp_path):
    result, saved = run_with_saves(tmp_path, make_client(reply([text("hi")])))
    assert result.status == "done"
    state = loop.AgentState.from_dict(json.loads(saved[-1]))
    assert state.ended
    with pytest.raises(loop.StateError, match="already ended"):
        loop.run_agent(get_agent("backend"), "", tmp_path, client=make_client(), state=state)


def test_a_state_belongs_to_one_agent(tmp_path):
    state = loop.AgentState.new("backend", "go")
    with pytest.raises(loop.StateError, match="'backend' agent, not 'qa'"):
        loop.run_agent(get_agent("qa"), "", tmp_path, client=make_client(), state=state)


def test_save_and_load_use_a_file_and_leave_no_temporary_file(tmp_path):
    state = loop.AgentState.new("backend", "go")
    path = tmp_path / "deep" / "run.state.json"
    state.save(path)
    assert loop.AgentState.load(path).to_dict() == state.to_dict()
    assert [p.name for p in path.parent.iterdir()] == ["run.state.json"]


@pytest.mark.parametrize("content", ["not json", '{"version": 99}', '{"version": 1, "agent": "backend"}', "[]"])
def test_a_wrong_or_damaged_file_is_a_clear_error(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(loop.StateError):
        loop.AgentState.load(path)
    with pytest.raises(loop.StateError, match="cannot read"):
        loop.AgentState.load(tmp_path / "missing.json")


# ---- the command line ----------------------------------------------------------------------


def cli_run(monkeypatch, tmp_path, client, *extra):
    monkeypatch.setattr(providers, "make_client", lambda provider, env_file=None: client)
    return cli.main(["--agent", "backend", "--workspace", str(tmp_path / "ws"), "--log-dir", str(tmp_path / "logs"),
                     "--state-file", str(tmp_path / "run.json"), *extra])


def test_cli_saves_the_state_and_resume_continues_it(monkeypatch, tmp_path, capsys):
    assert cli_run(monkeypatch, tmp_path, client_that(SCRIPT[0], api_down()), "--task", "go") == 1
    err = capsys.readouterr().err
    assert "run.json" in err and "--resume" in err  # it says what to do next
    assert loop.AgentState.load(tmp_path / "run.json").turns == 1

    assert cli_run(monkeypatch, tmp_path, client_that(*SCRIPT[1:]), "--resume") == 0  # no --task needed
    assert "continuing after turn 1" in capsys.readouterr().out
    assert loop.AgentState.load(tmp_path / "run.json").ended


def test_cli_does_not_overwrite_the_state_of_an_earlier_run(monkeypatch, tmp_path, capsys):
    (tmp_path / "run.json").write_text("keep me")
    assert cli_run(monkeypatch, tmp_path, make_client(), "--task", "go") == 2
    assert "already exists" in capsys.readouterr().err
    assert (tmp_path / "run.json").read_text() == "keep me"


def test_cli_resume_needs_a_state_file_that_can_be_read(monkeypatch, tmp_path, capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["--agent", "backend", "--workspace", str(tmp_path), "--resume"])
    assert caught.value.code == 2
    assert cli_run(monkeypatch, tmp_path, make_client(), "--resume") == 2  # the file does not exist
    assert "cannot read the run state" in capsys.readouterr().err


def test_cli_resume_of_a_finished_run_says_so(monkeypatch, tmp_path, capsys):
    assert cli_run(monkeypatch, tmp_path, make_client(reply([text("hi")])), "--task", "go") == 0
    assert cli_run(monkeypatch, tmp_path, make_client(), "--resume") == 2
    assert "already ended" in capsys.readouterr().err
