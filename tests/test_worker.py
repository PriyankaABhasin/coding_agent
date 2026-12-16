"""The worker as a real process, killed in the middle of a run (docs/TEMPORAL_PLAN.md, phase 6).

This is the test of the goal: a crash at any moment, and the run continues from the last finished step.
The worker is `python -m coding_agent.worker`, with a scripted model. The test kills it with SIGKILL while the
Backend agent waits for the model, starts a second worker, and checks that the run ends and that no finished
turn was paid for again."""

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("temporalio")
from temporalio.client import Client

from coding_agent.durable import workflows as wf
from coding_agent.store import RunStore
from helpers_durable import new_queue

ROOT = Path(__file__).resolve().parent.parent
ALL = ["product_architect", "backend", "frontend", "data_modelling", "orchestrator"]


def start_worker(address, runs, queue, log, slow=None):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'tests'}{os.pathsep}{ROOT}", "FAKE_MODEL_LOG": str(log),
           "CODING_AGENT_HEARTBEAT_SECONDS": "6", "CODING_AGENT_GRAPH_WATCH": "0"}
    if slow:
        env["FAKE_MODEL_SLOW"] = str(slow)
    process = subprocess.Popen(
        [sys.executable, "-m", "coding_agent.worker", "--address", address, "--runs-dir", str(runs), "--task-queue", queue,
         "--client-factory", "helpers_worker:make_client"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 60
    while time.time() < deadline:
        line = process.stdout.readline()
        if "Worker ready" in line:
            return process
        if process.poll() is not None:
            pytest.fail("the worker stopped at start:\n" + line + process.stdout.read())
    pytest.fail("the worker did not start")


def requests(log):
    rows = [line.split(",") for line in Path(log).read_text().split()]
    return [(agent, int(n), int(pid)) for agent, n, pid in rows]


def test_a_worker_killed_in_the_middle_of_a_run_is_replaced_and_the_run_completes(temporal_address, tmp_path):
    runs, log, queue = tmp_path / "runs", tmp_path / "requests.log", new_queue()
    log.write_text("")
    first = start_worker(temporal_address, runs, queue, log, slow=600)  # the Backend's second turn hangs

    async def go():
        client = await Client.connect(temporal_address)
        handle = await client.start_workflow(wf.RunWorkflow.run, wf.RunInput("run1", "a todo app", "m"),
                                             id="kill-" + queue, task_queue=queue)
        for _ in range(600):  # until the Backend agent is inside its second model call
            if ("backend", 3) in [(a, n) for a, n, _ in requests(log)]:
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("the Backend agent did not reach its second turn")
        first.send_signal(signal.SIGKILL)  # a crash. No clean shutdown.
        first.wait(10)
        killed_at = requests(log)
        second = start_worker(temporal_address, runs, queue, log)
        try:
            return killed_at, await asyncio.wait_for(handle.result(), 120)
        finally:
            second.terminate()
            second.wait(10)

    try:
        killed_at, summary = asyncio.run(go())
    finally:
        if first.poll() is None:
            first.kill()
    assert summary.status == "done" and {n: a["status"] for n, a in summary.agents.items()} == {n: "done" for n in ALL}

    seen = requests(log)
    first_pid = {pid for _, _, pid in killed_at}.pop() if len({pid for _, _, pid in killed_at}) == 1 else None
    assert first_pid is not None
    by_step = {}
    for agent, n, pid in seen:
        by_step.setdefault((agent, n), []).append(pid)
    # Everything that the killed worker finished was not asked again.
    assert by_step[("product_architect", 1)] == [first_pid] and by_step[("product_architect", 3)] == [first_pid]
    assert by_step[("backend", 1)] == [first_pid]
    # The model call that the kill cut was asked again, by the second worker.
    assert sorted(set(by_step[("backend", 3)])) != [first_pid] and len(by_step[("backend", 3)]) == 2
    store = RunStore(runs)
    assert store.latest_artifact("run1", "03_reconciliation_prd") is not None
    assert (store.workspace("run1", "backend") / "backend.md").read_text() == "# backend PRD"
