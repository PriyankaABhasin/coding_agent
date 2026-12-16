"""RunWorkflow on a real Temporal development server (docs/TEMPORAL_PLAN.md, phase 5):
the stages, the agents of a stage at the same time, a failed agent that waits for Retry or Skip, and one
resume signal for every agent that waits for credit. Scripted model: no network, no cost."""

import asyncio
from datetime import timedelta

import pytest

pytest.importorskip("temporalio")
from temporalio.client import Client
from temporalio.common import RetryPolicy

from coding_agent.durable import activities as act
from coding_agent.durable import workflows as wf
from coding_agent.durable.events import EventLog
from coding_agent.store import RunStore
from helpers_durable import FakeModel, new_queue, prd_script, running_worker
from test_store import status_error
from test_workflows import wait_for

pytestmark = pytest.mark.usefixtures("plain_agents")

PARALLEL = ["backend", "frontend", "data_modelling"]
ALL = ["product_architect", *PARALLEL, "orchestrator"]


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    fast = RetryPolicy(initial_interval=timedelta(milliseconds=20), backoff_coefficient=1.0, maximum_attempts=3,
                       non_retryable_error_types=["OutOfCredits", "BadRequest", "StateError"])
    monkeypatch.setitem(act.MODEL_OPTIONS, "retry_policy", fast)


def scripts(**changes):
    base = {name: prd_script(name) for name in ALL}
    base.update(changes)
    return base


def drive(address, tmp_path, model, scenario):
    store = RunStore(tmp_path / "runs")
    queue = new_queue()

    async def go():
        client = await Client.connect(address)
        async with running_worker(client, store, model, queue):
            handle = await client.start_workflow(
                wf.RunWorkflow.run, wf.RunInput("run1", "a todo app", "m", include_coder=False),
                id="run-" + new_queue(), task_queue=queue)
            return await scenario(handle, store)

    return asyncio.run(asyncio.wait_for(go(), 120)), store


def events(store):
    return EventLog(store.events_file("run1")).read()


def stage_order(store, status="running"):
    return [e["agent"] for e in events(store) if e["kind"] == "stage" and e["status"] == status]


async def agent_status(handle, name):
    return (await handle.query(wf.RunWorkflow.status))["agents"][name]["status"]


def test_the_whole_flow_runs_in_stages(temporal_address, tmp_path):
    model = FakeModel(**scripts())

    async def scenario(handle, store):
        return await handle.result()

    summary, store = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "done"
    assert {n: a["status"] for n, a in summary.agents.items()} == {n: "done" for n in ALL}
    order = stage_order(store)
    assert order[0] == "product_architect" and order[-1] == "orchestrator" and set(order[1:4]) == set(PARALLEL)
    for artifact in ("01_product_prd", "02_backend_prd", "02_frontend_prd", "02_data_prd", "03_reconciliation_prd"):
        assert store.latest_artifact("run1", artifact).startswith("# "), artifact
    assert "# product_architect PRD" in (store.prds_dir("run1") / "01_product_prd" / "product_architect.md").read_text()  # a PRD that an agent wrote as a file is kept as a folder
    kinds = [e["kind"] for e in events(store)]
    assert kinds[0] == "run_start" and kinds[-1] == "run_done"


def test_a_stage_gets_the_prds_of_the_stages_before_it(temporal_address, tmp_path):
    seen = {}

    def spy(name):
        def first_turn():
            seen[name] = True
            return prd_script(name)[0]
        return first_turn

    model = FakeModel(**scripts(backend=[spy("backend"), prd_script("backend")[1]]))

    async def scenario(handle, store):
        return await handle.result()

    _, store = drive(temporal_address, tmp_path, model, scenario)
    first_message = store.load_state(store.latest_state("run1", "backend")[0]).messages[0]["content"]
    assert "# product_architect PRD" in first_message  # the Product PRD that stage 1 wrote
    orchestrator = store.latest_state("run1", "orchestrator")[1].messages[0]["content"]
    assert "# backend PRD" in orchestrator and "# data_modelling PRD" in orchestrator


def test_the_agents_of_stage_two_run_at_the_same_time(temporal_address, tmp_path):
    """Each of the three first model calls waits until all three have started. In a flow that runs them one
    after another, the first would wait for ever."""
    import threading
    barrier = threading.Barrier(3, timeout=20)

    def meet(name):
        def first_turn():
            barrier.wait()
            return prd_script(name)[0]
        return first_turn

    model = FakeModel(**scripts(**{n: [meet(n), prd_script(n)[1]] for n in PARALLEL}))

    async def scenario(handle, store):
        return await handle.result()

    summary, _ = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "done"


def test_a_failed_agent_does_not_stop_the_others_and_waits_for_retry(temporal_address, tmp_path):
    model = FakeModel(**scripts(frontend=[status_error(400, "invalid request"), *prd_script("frontend")]))

    async def scenario(handle, store):
        await wait_for(lambda: any(e["kind"] == "needs_attention" for e in events(store)), "needs_attention")
        await wait_for(lambda: {"backend", "data_modelling"} <= set(stage_order(store, "running")), "siblings")
        while await agent_status(handle, "backend") != "done" or await agent_status(handle, "data_modelling") != "done":
            await asyncio.sleep(0.1)  # the two siblings finish while the failed one waits
        status = await handle.query(wf.RunWorkflow.status)
        assert await agent_status(handle, "frontend") == "needs_attention"
        assert "orchestrator" not in stage_order(store)  # the next stage waits for all three
        await handle.signal(wf.RunWorkflow.retry_agent, "frontend")
        return status, await handle.result()

    (waiting, summary), store = drive(temporal_address, tmp_path, model, scenario)
    assert waiting["status"] == "running" and waiting["agents"]["frontend"]["error"]
    assert summary.status == "done" and summary.agents["frontend"]["attempts"] == 2
    assert model.calls("backend") == [1, 3] and model.calls("data_modelling") == [1, 3]  # the siblings did not run again
    assert store.latest_artifact("run1", "02_frontend_prd") is not None
    assert stage_order(store).count("frontend") == 2


def test_skip_lets_the_run_go_on_without_that_agent(temporal_address, tmp_path):
    scripted = scripts(frontend=[status_error(400, "invalid request")])
    model = FakeModel(**scripted)

    async def scenario(handle, store):
        await wait_for(lambda: any(e["kind"] == "needs_attention" for e in events(store)), "needs_attention")
        await handle.signal(wf.RunWorkflow.skip_agent, "frontend")
        return await handle.result()

    summary, store = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "done"
    assert summary.agents["frontend"]["status"] == "skipped" and summary.agents["orchestrator"]["status"] == "done"
    assert store.latest_artifact("run1", "02_frontend_prd") is None


def test_a_signal_for_an_agent_that_did_not_fail_does_nothing(temporal_address, tmp_path):
    model = FakeModel(**scripts())

    async def scenario(handle, store):
        await handle.signal(wf.RunWorkflow.skip_agent, "orchestrator")
        await handle.signal(wf.RunWorkflow.retry_agent, "no_such_agent")
        return await handle.result()

    summary, _ = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "done" and summary.agents["orchestrator"]["status"] == "done"


def test_one_resume_signal_continues_every_agent_that_waits_for_credit(temporal_address, tmp_path):
    out = lambda: status_error(402, "Your credit balance is too low")  # noqa: E731
    model = FakeModel(**scripts(
        backend=[out(), *prd_script("backend")],
        frontend=[out(), *prd_script("frontend")],
        data_modelling=prd_script("data_modelling"),
    ))

    async def scenario(handle, store):
        await wait_for(lambda: sum(e["kind"] == "paused" for e in events(store)) == 2, "two pauses")
        await asyncio.sleep(0.5)
        assert not await handle.describe() is None
        assert await agent_status(handle, "data_modelling") in ("running", "done")  # the third agent was not held back
        await handle.signal(wf.RunWorkflow.resume)  # one signal to the run
        return await handle.result()

    summary, store = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "done"
    paused = [e["agent"] for e in events(store) if e["kind"] == "paused"]
    assert sorted(paused) == ["backend", "frontend"]
    assert sum(e["kind"] == "resumed" for e in events(store)) == 2


def test_stop_ends_the_run_and_the_agents_that_wait(temporal_address, tmp_path):
    model = FakeModel(**scripts(product_architect=[status_error(402, "no balance")]))

    async def scenario(handle, store):
        await wait_for(lambda: any(e["kind"] == "paused" for e in events(store)), "the pause")
        await handle.signal(wf.RunWorkflow.stop)
        return await handle.result()

    summary, store = drive(temporal_address, tmp_path, model, scenario)
    assert summary.status == "stopped"
    assert summary.agents["product_architect"]["status"] == "stopped"
    assert summary.agents["backend"]["status"] == "waiting" and "backend" not in stage_order(store)
    assert events(store)[-1] == {**events(store)[-1], "kind": "run_done", "status": "stopped"}
