"""Tests for the run store, the tool ledger, the typed model errors, and the pipeline with a store
(docs/TEMPORAL_PLAN.md, phase 2). Fake client: no network, no cost."""

import threading
from types import SimpleNamespace as NS

import anthropic
import pytest

from coding_agent import errors, loop, pipeline
from coding_agent.agents import get_agent
from coding_agent.store import Pointer, RunStore, StoreError
from test_loop import call, make_client, reply, text
from test_state import api_down, client_that


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "runs")


def status_error(status, message="x"):
    request = NS(method="POST", url="https://api.invalid/v1/messages")
    response = NS(status_code=status, headers={}, request=request)
    return anthropic.APIStatusError(message, response=response, body=None)


# ---- the store ----


def test_a_state_is_saved_under_a_new_key_each_time_and_never_overwritten(store):
    state = loop.AgentState.new("backend", "go")
    first = store.save_state("r1", "backend", state)
    state.turns = 1
    second = store.save_state("r1", "backend", state)
    assert first.key != second.key and first.sha256 != second.sha256
    assert store.load_state(first).turns == 0  # the old state is still there, unchanged
    assert store.load_state(second).turns == 1
    pointer, latest = store.latest_state("r1", "backend")
    assert pointer == second and latest.turns == 1


def test_a_changed_file_does_not_match_its_pointer(store):
    pointer = store.save_state("r1", "backend", loop.AgentState.new("backend", "go"))
    (store.root / pointer.key).write_text("{}")
    with pytest.raises(StoreError, match="does not match"):
        store.load_state(pointer)


def test_a_damaged_newest_state_is_skipped(store):
    store.save_state("r1", "backend", loop.AgentState.new("backend", "go"))
    (store.root / "r1" / "states" / "backend" / "000002.json").write_text("{not json")
    pointer, state = store.latest_state("r1", "backend")
    assert pointer.key.endswith("000001.json") and state.agent == "backend"


def test_a_pointer_cannot_leave_the_store(store, tmp_path):
    (tmp_path / "secret.txt").write_text("x")
    with pytest.raises(StoreError, match="leaves"):
        store.read(Pointer("../secret.txt", "0"))


@pytest.mark.parametrize("bad", ["../x", "a/b", "", ".hidden", "a" * 65, "a b"])
def test_run_ids_and_agent_names_are_checked(store, bad):
    with pytest.raises(StoreError):
        store.run_dir(bad)
    with pytest.raises(StoreError):
        store.workspace("r1", bad)


def test_two_writers_never_take_the_same_name(store):
    pointers = []
    threads = [threading.Thread(target=lambda: pointers.append(store.save_artifact("r1", "p", "text"))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len({p.key for p in pointers}) == 8


def test_artifacts_have_versions_and_the_latest_wins(store):
    assert store.latest_artifact("r1", "01_product_prd") is None
    store.save_artifact("r1", "01_product_prd", "one")
    store.save_artifact("r1", "01_product_prd", "two")
    assert store.latest_artifact("r1", "01_product_prd") == "two"


def test_the_first_result_of_an_agent_stays(store):
    store.save_result("r1", "backend", {"status": "done"})
    store.save_result("r1", "backend", {"status": "failed"})  # a late retry
    assert store.load_result("r1", "backend") == {"status": "done"}
    store.clear_result("r1", "backend")
    assert store.load_result("r1", "backend") is None


# ---- the ledger ----


def test_the_ledger_keeps_the_first_result_of_a_call(store):
    ledger = store.ledger("r1", "backend")
    assert ledger.get("toolu_1") is None
    ledger.put("toolu_1", {"content": "first", "is_error": False})
    ledger.put("toolu_1", {"content": "second", "is_error": True})
    assert ledger.get("toolu_1") == {"id": "toolu_1", "content": "first", "is_error": False}
    assert ledger.get("toolu_2") is None


def test_a_call_in_the_ledger_is_not_run_again(tmp_path, store):
    """add_symbol is not safe to run twice. With the ledger, the second run returns the stored result."""
    spec = get_agent("coder")
    ledger = store.ledger("r1", "coder")
    script = [reply([call("c1", "write_file", path="m.py", content="def f():\n    return 1\n")], "tool_use")]
    first = loop.run_agent(spec, "go", tmp_path / "w", client=make_client(*script), max_turns=1, ledger=ledger)
    assert first.status == "max_turns" and ledger.get("c1")["is_error"] is False
    (tmp_path / "w" / "m.py").write_text("changed by someone else")
    again = loop.run_agent(spec, "go", tmp_path / "w", client=make_client(*script), max_turns=1, ledger=ledger)
    assert again.files_written == ["m.py"]
    assert (tmp_path / "w" / "m.py").read_text() == "changed by someone else"  # the write did not run again


# ---- the typed errors ----


@pytest.mark.parametrize("error, kind, retryable", [
    (status_error(402, "Payment Required"), "OutOfCredits", False),
    (status_error(400, "Your credit balance is too low to access the Anthropic API."), "OutOfCredits", False),
    (status_error(400, "messages: field required"), "BadRequest", False),
    (status_error(401, "invalid x-api-key"), "BadRequest", False),
    (status_error(429, "slow down"), "RateLimited", True),
    (status_error(529, "overloaded"), "Unavailable", True),
    (status_error(500, "oops"), "Unavailable", True),
    (api_down(), "Unavailable", True),
])
def test_sdk_errors_become_typed_errors(error, kind, retryable):
    typed = errors.classify(error)
    assert (typed.kind, typed.retryable) == (kind, retryable)


def test_an_error_that_is_not_from_the_api_is_not_typed():
    assert errors.classify(KeyError("x")) is None


def test_ask_model_raises_the_typed_error(tmp_path):
    run = loop.make_run(get_agent("backend"), tmp_path, client=client_that(status_error(402, "no balance")))
    with pytest.raises(errors.OutOfCredits):
        loop.ask_model(run, loop.AgentState.new("backend", "go"))


def test_out_of_credits_ends_the_loop_with_api_error_and_a_state_that_can_continue(tmp_path):
    saved = []
    result = loop.run_agent(get_agent("backend"), "go", tmp_path, client=client_that(status_error(402, "no balance")),
                            on_state=saved.append)
    assert result.status == "api_error" and "out of credits" in result.error
    assert not saved[-1].ended


# ---- the pipeline with a store ----


def agent_of(kwargs):
    first = str(kwargs["messages"][0]["content"])
    for agent, task in (("product_architect", "Write the Product PRD"), ("backend", "Write the Backend PRD"),
                        ("frontend", "Write the Frontend PRD"), ("data_modelling", "Write the Data Modelling PRD"),
                        ("orchestrator", "Reconcile the PRDs")):
        if task in first:
            return agent
    raise AssertionError(first[:80])


def writes_a_prd_then_finishes(kwargs):
    """The fake model of every agent: turn 1 writes a PRD file, turn 2 says it is done."""
    agent = agent_of(kwargs)
    if any(m["role"] == "assistant" for m in kwargs["messages"]):
        return reply([text("Done.")])
    return reply([call(f"w-{agent}", "write_file", path=f"{agent}.md", content=f"# {agent} PRD")], "tool_use")


def fake_client(behave, seen):
    def stream(**kwargs):
        seen.append(agent_of(kwargs))
        outcome = behave(kwargs)
        if isinstance(outcome, Exception):
            raise outcome
        return make_client(outcome).messages.stream(**kwargs)

    return NS(messages=NS(stream=stream))


def run_flow(store, client, run_id="r1"):
    events = []
    status = pipeline.run_pipeline("a todo app", store.run_dir(run_id), client=client, model="m", compat=False,
                                   include_coder=False, emit=events.append, cancel=threading.Event(),
                                   store=store, run_id=run_id)
    return status, events


def test_a_flow_that_ran_out_of_credit_continues_where_it_stopped(store, plain_agents):
    def product_only(kwargs):  # the Product agent works. The next three agents have no credit.
        return writes_a_prd_then_finishes(kwargs) if agent_of(kwargs) == "product_architect" else status_error(402, "no balance")

    first_seen = []
    status, _ = run_flow(store, fake_client(product_only, first_seen))
    assert status == "failed"
    assert store.load_result("r1", "product_architect")["status"] == "done"
    assert store.latest_artifact("r1", "01_product_prd").strip() == "# product_architect PRD"
    assert store.load_result("r1", "backend") is None  # no credit is not a final end: it can continue

    # After the top-up, a new process runs the same flow on the same run id.
    seen = []
    status, events = run_flow(store, fake_client(writes_a_prd_then_finishes, seen))
    assert status == "done"
    assert "product_architect" not in seen  # not paid for again
    assert any(e.get("status") == "resumed_done" and e["agent"] == "product_architect" for e in events)
    assert sorted(seen) == sorted(["backend", "frontend", "data_modelling", "orchestrator"] * 2)  # two turns each
    assert store.latest_artifact("r1", "03_reconciliation_prd") is not None
