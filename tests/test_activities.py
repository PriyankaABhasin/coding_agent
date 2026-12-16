"""Each activity alone (docs/TEMPORAL_PLAN.md, phase 3). Temporal's ActivityEnvironment runs an activity
without a server. Fake model client: no network, no cost."""

import dataclasses
import json
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("temporalio")
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from coding_agent import loop
from coding_agent.durable import activities as act
from coding_agent.durable.events import EventLog
from coding_agent.store import RunStore
from test_loop import call, make_client, reply, text
from test_store import status_error

CONFIG = act.AgentConfig(run_id="r1", agent="backend", model="m")


class Harness:
    """An Activities object with a fake model, and the way to run one of its activities alone."""

    def __init__(self, tmp_path, *responses):
        self.store = RunStore(tmp_path / "runs")
        self.client = make_client(*responses)
        self.acts = act.Activities(self.store, lambda: self.client)

    def run(self, activity_fn, arg, attempt=1):
        env = ActivityEnvironment()
        env.info = dataclasses.replace(env.info, attempt=attempt)
        return env.run(activity_fn, arg)

    def start(self, task="go"):
        state = loop.AgentState.new("backend", task)
        return StateRefLike(self.store.save_state("r1", "backend", state))


def StateRefLike(pointer):
    return act.StateRef(pointer, 0)


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path, reply([call("c1", "write_file", path="a.md", content="one")], "tool_use"), reply([text("All done.")]))


def test_prepare_agent_builds_the_first_state_and_is_safe_to_run_twice(tmp_path):
    h = Harness(tmp_path)
    ref = h.run(h.acts.prepare_agent, act.PrepareInput(CONFIG, "a todo app"))
    state = h.store.load_state(ref.pointer)
    assert state.agent == "backend" and state.turns == 0 and "Backend PRD" in state.messages[0]["content"]
    again = h.run(h.acts.prepare_agent, act.PrepareInput(CONFIG, "a todo app"))
    assert again.pointer == ref.pointer  # an earlier attempt already did it. No second state.


def test_model_turn_saves_a_new_state_and_says_which_tools_to_run(h):
    ref = h.start()
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    assert (turn.action, turn.turns) == ("tools", 1)
    assert turn.calls == [{"id": "c1", "name": "write_file", "input": {"path": "a.md", "content": "one"}, "turn": 1}]
    assert turn.pointer != ref.pointer
    assert h.store.load_state(ref.pointer).turns == 0  # the state it was given is not changed
    saved = h.store.load_state(turn.pointer)
    assert saved.turns == 1 and saved.messages[-1]["role"] == "assistant"
    assert json.dumps(saved.to_dict())  # plain data
    kinds = [e["kind"] for e in EventLog(h.store.events_file("r1")).read()]
    assert "turn" in kinds


def test_a_model_turn_that_runs_again_starts_from_the_same_state(h):
    ref = h.start()
    first = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    h.client.responses.insert(0, reply([call("c1", "write_file", path="a.md", content="one")], "tool_use"))
    second = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer), attempt=2)  # a retry
    assert second.turns == first.turns == 1 and second.pointer != first.pointer
    marker = [e for e in EventLog(h.store.events_file("r1")).read() if e["kind"] == "retry"]
    assert marker and marker[0]["attempt"] == 2  # the page can show that the turn started again


@pytest.mark.parametrize("error, kind, non_retryable", [
    (status_error(402, "no balance"), "OutOfCredits", True),
    (status_error(400, "Your credit balance is too low"), "OutOfCredits", True),
    (status_error(400, "bad field"), "BadRequest", True),
    (status_error(429, "slow"), "RateLimited", False),
    (status_error(529, "overloaded"), "Unavailable", False),
])
def test_a_model_error_reaches_temporal_with_its_type(tmp_path, error, kind, non_retryable):
    h = Harness(tmp_path)
    h.client = NS(messages=NS(stream=lambda **kw: (_ for _ in ()).throw(error)))
    ref = h.start()
    with pytest.raises(ApplicationError) as raised:
        h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    assert (raised.value.type, raised.value.non_retryable) == (kind, non_retryable)
    assert h.store.load_state(ref.pointer).turns == 0


def test_the_retry_policy_gives_up_at_once_on_no_credit_and_a_bad_request():
    policy = act.MODEL_OPTIONS["retry_policy"]
    assert {"OutOfCredits", "BadRequest"} <= set(policy.non_retryable_error_types)
    assert "RateLimited" not in policy.non_retryable_error_types and policy.maximum_attempts > 1


def test_run_tool_writes_the_file_and_the_ledger_and_is_safe_to_run_twice(h):
    ref = h.start()
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    done = h.run(h.acts.run_tool, act.ToolInput(CONFIG, turn.calls[0]))
    assert done == act.ToolDone("c1", False)
    target = h.store.workspace("r1", "backend") / "a.md"
    assert target.read_text() == "one"
    target.write_text("changed")
    h.run(h.acts.run_tool, act.ToolInput(CONFIG, turn.calls[0]), attempt=2)
    assert target.read_text() == "changed"  # the write did not run again
    assert h.store.ledger("r1", "backend").get("c1")["is_error"] is False


def test_a_tool_error_is_a_result_and_not_a_failure(h):
    done = h.run(h.acts.run_tool, act.ToolInput(CONFIG, {"id": "x", "name": "read_file", "input": {"path": "nope.md"}, "turn": 1}))
    assert done.is_error is True


def test_commit_tools_puts_the_ledger_results_into_the_state(h):
    ref = h.start()
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    h.run(h.acts.run_tool, act.ToolInput(CONFIG, turn.calls[0]))
    committed = h.run(h.acts.commit_tools, act.CommitInput(CONFIG, turn.pointer, turn.calls))
    state = h.store.load_state(committed.pointer)
    assert state.messages[-1]["content"][0]["tool_use_id"] == "c1"
    assert state.written == ["a.md"] and state.called == ["write_file"]


def test_commit_tools_without_a_ledger_result_fails_and_is_not_retried(h):
    ref = h.start()
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    with pytest.raises(ApplicationError) as raised:
        h.run(h.acts.commit_tools, act.CommitInput(CONFIG, turn.pointer, turn.calls))
    assert raised.value.type == "StateError" and raised.value.non_retryable


def test_a_pointer_to_a_changed_state_is_refused(h):
    ref = h.start()
    (h.store.root / ref.pointer.key).write_text("{}")
    with pytest.raises(ApplicationError) as raised:
        h.run(h.acts.model_turn, act.StepInput(CONFIG, ref.pointer))
    assert raised.value.type == "StateError"


def test_run_gates_ends_a_finished_agent(tmp_path):
    h = Harness(tmp_path, reply([text("All done.")]))
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, h.start().pointer))
    assert turn.action == "check"
    end = h.run(h.acts.run_gates, act.StepInput(CONFIG, turn.pointer))
    assert (end.action, end.status, end.final) == ("end", "done", True)


def test_finish_agent_keeps_a_final_end_and_not_one_that_can_continue(h):
    ref = h.start()
    result = h.run(h.acts.finish_agent, act.FinishInput(CONFIG, ref.pointer, "api_error", "no credit", final=False))
    assert result.final is False and h.store.load_result("r1", "backend") is None
    assert not h.store.load_state(result.pointer).ended
    result = h.run(h.acts.finish_agent, act.FinishInput(CONFIG, ref.pointer, "done", None, final=True))
    assert h.store.load_result("r1", "backend")["status"] == "done"
    assert h.store.load_state(result.pointer).ended
    assert [e["status"] for e in EventLog(h.store.events_file("r1")).read() if e["kind"] == "done"] == ["api_error", "done"]


def test_reopen_agent_lets_an_ended_agent_continue_with_its_state(tmp_path):
    h = Harness(tmp_path, reply([text("All done.")]))
    turn = h.run(h.acts.model_turn, act.StepInput(CONFIG, h.start().pointer))
    failed = h.run(h.acts.finish_agent, act.FinishInput(CONFIG, turn.pointer, "failed", "x", final=True))
    ref = h.run(h.acts.reopen_agent, act.ReopenInput(CONFIG, failed.pointer))
    state = h.store.load_state(ref.pointer)
    assert not state.ended and state.turns == 1
    assert state.messages[-1]["role"] == "user"  # the conversation ends with the user, so the model can answer
    assert h.store.load_result("r1", "backend") is None


def test_collect_prd_keeps_the_prd_for_the_next_agents_and_as_an_artifact(h):
    state = loop.AgentState.new("backend", "go")
    state.final_text = "# Backend PRD\nbody"
    pointer = h.store.save_state("r1", "backend", state)
    assert h.run(h.acts.collect_prd, act.CollectInput(CONFIG, pointer)) is True
    assert (h.store.prds_dir("r1") / "02_backend_prd.md").read_text().startswith("# Backend PRD")
    assert h.store.latest_artifact("r1", "02_backend_prd").startswith("# Backend PRD")


def test_emit_event_appends_to_the_log_with_a_number_for_each_event(h):
    h.run(h.acts.emit_event, act.EmitInput("r1", {"kind": "stage", "agent": "backend", "status": "running"}))
    h.run(h.acts.emit_event, act.EmitInput("r1", {"kind": "paused", "agent": "backend"}))
    log = EventLog(h.store.events_file("r1"))
    assert [(e["i"], e["kind"]) for e in log.read()] == [(0, "stage"), (1, "paused")]
    assert [e["i"] for e in log.read(after=0)] == [1]


def test_the_event_log_ignores_a_line_that_is_still_being_written(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    log.append({"kind": "a"})
    with log.path.open("ab") as handle:
        handle.write(b'{"kind": "b"')  # no newline yet
    assert [e["kind"] for e in log.read()] == ["a"]


def test_every_activity_is_registered(h):
    names = {a.__temporal_activity_definition.name for a in h.acts.all()}
    assert names == {"prepare_agent", "model_turn", "run_tool", "commit_tools", "run_gates", "finish_agent",
                     "reopen_agent", "collect_prd", "emit_event"}
