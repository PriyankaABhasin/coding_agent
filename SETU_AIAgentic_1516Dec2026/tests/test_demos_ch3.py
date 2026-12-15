"""Chapter 3 (demos): smoke-run the Temporal demos on the time-skipping test server.

The lab runs d01 and d03 against `temporal server start-dev`; here they run
in-process so a broken demo is caught without a server. Marked "temporal".
"""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from demos.ch3 import d01_replay_basics, d03_retry_backoff

pytestmark = pytest.mark.temporal
REPO_ROOT = Path(__file__).resolve().parents[1]


def in_env(test):
    async def go():
        try:
            env = await WorkflowEnvironment.start_time_skipping()
        except Exception as exc:
            pytest.skip(f"Temporal test server unavailable: {exc}")
        async with env:
            await test(env)
    asyncio.run(go())


def test_d01_three_steps_run_in_order(monkeypatch, capsys):
    monkeypatch.setattr(d01_replay_basics, "SECONDS", 1)

    async def test(env):
        async with Worker(env.client, task_queue="t", workflows=[d01_replay_basics.ThreeSteps],
                          activities=[d01_replay_basics.slow_step]):
            result = await env.client.execute_workflow(d01_replay_basics.ThreeSteps.run,
                                                       id="d01", task_queue="t")
        assert result == [f"activity {n} finished on attempt 1" for n in (1, 2, 3)]
    in_env(test)
    assert "activity 2 attempt=1: started" in capsys.readouterr().out


def test_d03_fails_three_times_then_succeeds(capsys):
    async def test(env):
        assert await d03_retry_backoff.run_demo(env.client) == "succeeded on attempt 4"
    in_env(test)
    out = capsys.readouterr().out
    assert [f"attempt {n}" in out for n in (1, 2, 3, 4)] == [True] * 4


def test_d02_shows_nondeterminism_and_the_fix():
    result = subprocess.run([sys.executable, "-m", "demos.ch3.d02_nondeterminism"], cwd=REPO_ROOT,
                            capture_output=True, text=True, timeout=180)
    if "Temporal test server" in result.stderr and result.returncode:
        pytest.skip("Temporal test server unavailable")
    assert result.returncode == 0, result.stderr[-2000:]
    fixed = result.stdout.split("FixedSampler:")[1]
    assert "NondeterminismError" not in fixed and fixed.count("OK, same decisions") == 8
    # BuggySampler replays cleanly only when randint repeats its value (1 in 3 per replay),
    # so all 8 replays passing (a false failure here) happens about once in 6,500 runs.
    assert "NondeterminismError" in result.stdout.split("FixedSampler:")[0]
