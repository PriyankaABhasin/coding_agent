"""AgentWorkflow on a real Temporal development server (docs/TEMPORAL_PLAN.md, phase 4).
The worker runs in the test process. The model is a script: no network, no cost.

To make the saved history for the replay test again, after a change that is meant to change the workflow:
    REGEN_HISTORY=1 pytest tests/test_workflows.py -k replay
"""

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("temporalio")
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.worker import Replayer

from coding_agent.durable import activities as act
from coding_agent.durable import workflows as wf
from coding_agent.durable.events import EventLog
from coding_agent.store import RunStore
from helpers_durable import FakeModel, call, new_queue, prd_script, reply, running_worker, text
from test_store import status_error

HISTORY = Path(__file__).parent / "data" / "agent_workflow_history.json"
CONFIG = act.AgentConfig(run_id="r1", agent="backend", model="m")

pytestmark = pytest.mark.usefixtures("plain_agents")


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    """The real policy waits 2 seconds or more between attempts. The tests wait 20 milliseconds."""
    fast = RetryPolicy(initial_interval=timedelta(milliseconds=20), backoff_coefficient=1.0, maximum_attempts=4,
                       non_retryable_error_types=["OutOfCredits", "BadRequest", "StateError"])
    monkeypatch.setitem(act.MODEL_OPTIONS, "retry_policy", fast)


def drive(address, tmp_path, model, scenario, config=CONFIG):
    """Start a worker and run `scenario(client, store, queue)` while it works."""
    store = RunStore(tmp_path / "runs")
    queue = new_queue()

    async def go():
        client = await Client.connect(address)
        async with running_worker(client, store, model, queue):
            return await scenario(client, store, queue)

    return asyncio.run(asyncio.wait_for(go(), 90)), store


def start_agent(client, queue, config=CONFIG, **kw):
    return client.start_workflow(wf.AgentWorkflow.run, wf.AgentInput(config, "a todo app", **kw),
                                 id=f"agent-{config.run_id}-{config.agent}-{new_queue()}", task_queue=queue)


async def wait_for(check, what, seconds=30):
    for _ in range(int(seconds * 20)):
        value = check()
        if value:
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("timed out: " + what)


async def count_runs(client, handle):
    """How many runs of one workflow id there were: each continue-as-new ends a run and starts the next."""
    from temporalio.api.enums.v1 import EventType

    run_id, count = handle.first_execution_run_id, 0
    while run_id:
        history = await client.get_workflow_handle(handle.id, run_id=run_id).fetch_history()
        last = history.events[-1]
        count += 1
        run_id = (last.workflow_execution_continued_as_new_event_attributes.new_execution_run_id
                  if last.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CONTINUED_AS_NEW else None)
    return count


def kinds(store, run_id="r1"):
    return [e["kind"] for e in EventLog(store.events_file(run_id)).read()]


# ---- a run, from the first turn to the end ----


def test_an_agent_workflow_runs_to_the_end(temporal_address, tmp_path):
    model = FakeModel(backend=prd_script("backend", extra_turns=1))

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.final, result.turns, result.files) == ("done", True, 3, 2)
    assert store.load_state(result.pointer).ended
    assert store.load_result("r1", "backend")["status"] == "done"
    assert (store.workspace("r1", "backend") / "backend.md").read_text() == "# backend PRD"
    assert len(model.requests) == 3  # one call for each turn
    assert {"turn", "act", "observe", "done"} <= set(kinds(store))


def test_a_workflow_that_fails_for_a_bad_request_ends_as_failed_without_retrying(temporal_address, tmp_path):
    model = FakeModel(backend=[status_error(400, "messages: field required")])

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.final) == ("failed", True) and "field required" in result.error
    assert len(model.requests) == 1  # no retry
    assert store.load_result("r1", "backend")["status"] == "failed"


def test_a_rate_limit_is_retried_and_the_turn_is_not_lost(temporal_address, tmp_path):
    model = FakeModel(backend=[status_error(429, "slow"), status_error(529, "overloaded"), *prd_script("backend")])

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert result.status == "done" and result.turns == 2  # the failed attempts are not counted as turns
    assert len(model.requests) == 4
    assert "retry" in kinds(store)  # the page can show that a turn started again


def test_retries_that_run_out_end_the_agent_in_a_state_that_can_continue(temporal_address, tmp_path):
    model = FakeModel(backend=[status_error(429, "slow")] * 4)

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.final) == ("api_error", False)
    assert not store.load_state(result.pointer).ended and store.load_result("r1", "backend") is None


def test_the_turn_limit_ends_the_agent_in_a_state_that_can_continue(temporal_address, tmp_path):
    model = FakeModel(backend=prd_script("backend", extra_turns=5))

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue, max_turns=2)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.turns, result.final) == ("max_turns", 2, False)


# ---- no credit: pause, then resume at the same step ----


def test_no_credit_pauses_the_agent_and_a_resume_signal_continues_at_the_same_step(temporal_address, tmp_path):
    model = FakeModel(backend=[
        prd_script("backend")[0],  # turn 1 works
        status_error(402, "Your credit balance is too low"),  # turn 2: no credit
        prd_script("backend")[1],  # turn 2 again, after the top-up
    ])

    async def scenario(client, store, queue):
        handle = await start_agent(client, queue)
        await wait_for(lambda: "paused" in kinds(store), "the pause event")
        progress = await handle.query(wf.AgentWorkflow.progress)
        calls_while_paused = len(model.requests)
        await asyncio.sleep(1.0)
        assert len(model.requests) == calls_while_paused  # it waits. It does not retry in a loop.
        await handle.signal(wf.AgentWorkflow.resume)
        return progress, await handle.result()

    (progress, result), store = drive(temporal_address, tmp_path, model, scenario)
    assert progress == {"status": "paused_no_credits", "turns": 1}
    assert (result.status, result.turns) == ("done", 2)
    assert model.calls("backend") == [1, 3, 3]  # turn 2 was asked twice, with the same messages. Turn 1 once.
    paused = next(e for e in EventLog(store.events_file("r1")).read() if e["kind"] == "paused")
    assert paused["reason"] == "out_of_credits" and "credit balance" in paused["message"]
    assert "resumed" in kinds(store)


def test_stop_while_paused_ends_the_agent_in_a_state_that_can_continue(temporal_address, tmp_path):
    model = FakeModel(backend=[status_error(402, "no balance")])

    async def scenario(client, store, queue):
        handle = await start_agent(client, queue)
        await wait_for(lambda: "paused" in kinds(store), "the pause event")
        await handle.signal(wf.AgentWorkflow.stop)
        return await handle.result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.final) == ("stopped", False)
    assert not store.load_state(result.pointer).ended


def test_a_resume_signal_that_arrives_before_the_pause_is_not_remembered_for_the_next_one(temporal_address, tmp_path):
    """Two no-credit pauses in a row each need their own resume."""
    model = FakeModel(backend=[status_error(402, "no"), status_error(402, "no"), *prd_script("backend")])

    async def scenario(client, store, queue):
        handle = await start_agent(client, queue)
        await wait_for(lambda: kinds(store).count("paused") == 1, "the first pause")
        await handle.signal(wf.AgentWorkflow.resume)
        await wait_for(lambda: kinds(store).count("paused") == 2, "the second pause")
        await asyncio.sleep(0.5)
        assert (await handle.describe()).status.name == "RUNNING"
        await handle.signal(wf.AgentWorkflow.resume)
        return await handle.result()

    result, _ = drive(temporal_address, tmp_path, model, scenario)
    assert result.status == "done"


# ---- a crashed activity, a long run, a changed workflow ----


def test_an_activity_that_crashes_is_run_again_and_the_work_before_it_is_not_repeated(temporal_address, tmp_path):
    def crash():
        raise RuntimeError("the worker died here")

    model = FakeModel(backend=[prd_script("backend")[0], crash, prd_script("backend")[1]])

    async def scenario(client, store, queue):
        return await (await start_agent(client, queue)).result()

    result, store = drive(temporal_address, tmp_path, model, scenario)
    assert result.status == "done"
    assert model.calls("backend") == [1, 3, 3]  # turn 1 was asked once
    assert store.ledger("r1", "backend").get("backend-w") is not None


def test_a_long_run_continues_as_new_and_keeps_its_state_and_its_turn_limit(temporal_address, tmp_path):
    model = FakeModel(backend=prd_script("backend", extra_turns=4))  # 6 turns

    async def scenario(client, store, queue):
        handle = await start_agent(client, queue, max_turns=10, continue_after_turns=2)
        result = await handle.result()  # follows the new runs
        return result, await count_runs(client, handle)

    (result, run_count), store = drive(temporal_address, tmp_path, model, scenario)
    assert (result.status, result.turns) == ("done", 6)
    assert model.calls("backend") == [1, 3, 5, 7, 9, 11]  # no turn was asked twice
    assert run_count >= 3  # the history was started again at turns 2 and 4


def test_the_saved_history_still_replays_with_the_code(temporal_address, tmp_path):
    """The history of a run is replayed against today's workflow code. A change in the order or the number of
    steps fails here, as it would fail a workflow that is running (docs/TEMPORAL_PLAN.md, section 4)."""
    model = FakeModel(backend=[status_error(402, "no"), *prd_script("backend", extra_turns=1)])

    async def scenario(client, store, queue):
        handle = await start_agent(client, queue)
        await wait_for(lambda: "paused" in kinds(store), "the pause event")
        await handle.signal(wf.AgentWorkflow.resume)
        await handle.result()
        return (await handle.fetch_history()).to_json()

    history_json, _ = drive(temporal_address, tmp_path, model, scenario)
    if os.environ.get("REGEN_HISTORY"):
        HISTORY.write_text(json.dumps(json.loads(history_json), indent=1))
    saved = json.loads(HISTORY.read_text())
    from temporalio.client import WorkflowHistory

    async def replay(history):
        await Replayer(workflows=[wf.AgentWorkflow]).replay_workflow(history)

    asyncio.run(replay(WorkflowHistory.from_json("agent-replay", saved)))  # the saved history
    asyncio.run(replay(WorkflowHistory.from_json("agent-replay-2", json.loads(history_json))))  # and the one just made


def test_the_agent_workflow_code_has_no_effects():
    """The determinism rules, as a text check: no clock, no random numbers, no file access in workflow code."""
    source = Path(wf.__file__).read_text()
    for forbidden in ("import random", "import time", "datetime.now", "time.time", "open(", "uuid.uuid4", "os.environ", "threading"):
        assert forbidden not in source, forbidden
