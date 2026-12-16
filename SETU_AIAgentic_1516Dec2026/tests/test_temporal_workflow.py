"""Chapter 3, Topics 27, 31 and 34: the review workflow, with mocked activities.

Uses Temporal's time-skipping test server, which the SDK downloads on first
use: waiting out a 2-minute approval timeout takes milliseconds. Marked
"temporal"; skipped automatically if the server cannot be started.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from reviewer import telemetry
from reviewer.temporal.activities import (Approval, ReviewRequest, SpecialistTask, VerifyTask,
                                          verify_and_merge_activity)
from reviewer.temporal.start import start_review
from reviewer.temporal.workflow import TASK_QUEUE, ReviewWorkflow

pytestmark = pytest.mark.temporal
SHA = "da120acb8caac6340cf02766ac4cfb2eb43d2d29"
PLAN = {"specialists": ["security", "compliance"], "briefs": {"security": "s", "compliance": "c"},
        "added_by_rules": [], "dropped": [], "tokens": 10}


def mocked(max_severity="high", failing=None):
    @activity.defn(name="plan_activity")
    async def plan(request: ReviewRequest) -> dict:
        return PLAN

    @activity.defn(name="specialist_activity")
    async def specialist(task: SpecialistTask) -> dict:
        if task.name == failing:
            raise ApplicationError("credit balance too low", type="BadRequestError", non_retryable=True)
        return {"specialist": task.name, "stop_reason": "submitted", "tokens": 5, "detail": "",
                "report": {"commit": task.commit, "summary": "", "findings": []}}

    @activity.defn(name="verify_and_merge_activity")
    async def verify_merge(task: VerifyTask) -> dict:
        return {"status": "complete", "commit": task.commit, "max_severity": max_severity}

    return [plan, specialist, verify_merge]


def in_env(test):
    async def go():
        try:
            env = await WorkflowEnvironment.start_time_skipping()
        except Exception as exc:  # no download possible (offline CI, proxy, ...)
            pytest.skip(f"Temporal test server unavailable: {exc}")
        async with env:
            await test(env)
    asyncio.run(go())


async def wait_for_status(handle, wanted, tries=200):
    for _ in range(tries):
        if await handle.query(ReviewWorkflow.current_status) == wanted:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"workflow never reached {wanted!r}")


def test_workflow_id_and_no_approval_needed_below_high():
    async def test(env):
        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                          activities=mocked("medium")):
            handle = await start_review(env.client, SHA, 120)
            assert handle.id == f"review-{SHA}"
            report = await handle.result()
            assert report["max_severity"] == "medium" and "approval" not in report
            assert await handle.query(ReviewWorkflow.current_status) == "done"
    in_env(test)


def test_approval_signal_is_recorded_on_the_report():
    async def test(env):
        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                          activities=mocked("critical")):
            handle = await start_review(env.client, SHA, 24 * 3600)
            await wait_for_status(handle, "awaiting_approval")
            await handle.signal(ReviewWorkflow.approve, Approval("maybe", "intern"))  # ignored
            await handle.signal(ReviewWorkflow.approve, Approval("accept_risk", "dana", "hotfix"))
            approval = (await handle.result())["approval"]
            assert {k: approval[k] for k in ("decision", "by", "note")} == \
                {"decision": "accept_risk", "by": "dana", "note": "hotfix"}
            assert approval["at"]
    in_env(test)


def test_silence_never_approves():
    async def test(env):
        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                          activities=mocked("high")):
            handle = await start_review(env.client, SHA, 120)  # the lab's 2 minutes
            approval = (await handle.result())["approval"]
            assert approval["decision"] == "block" and approval["by"] == "timeout"
    in_env(test)


def test_failed_specialist_makes_the_report_incomplete(target_build, monkeypatch):
    # The real verify/merge reads the commit (scanners, injection detector): point it at
    # the session's target repo, so the test never depends on a local work/target.
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))

    async def test(env):
        plan, specialist, _ = mocked(failing="compliance")
        with ThreadPoolExecutor(max_workers=2) as executor:  # the real verify/merge is sync
            async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                              activities=[plan, specialist, verify_and_merge_activity],
                              activity_executor=executor):
                report = await (await start_review(env.client, SHA, 120)).result()
        assert report["status"] == "incomplete" and "findings" not in report
        [missing] = report["incomplete_specialists"]
        assert missing["specialist"] == "compliance" and missing["stop_reason"] == "activity_failed"
        assert "credit balance too low" in missing["detail"]
    in_env(test)


def test_real_activities_survive_simulated_rate_limits(target_build, fake_model, monkeypatch, spans):
    """End to end: real activities, scripted model, FAKE_RATE_LIMITS=2.

    Chapter 6: every attempt's span joins the starter's trace, with its attempt number."""
    from reviewer.temporal.activities import plan_activity, specialist_activity
    from tests.helpers import report, tool_turn

    sha = target_build["by_id"]["safe_refactor"]["sha"]  # routing rules pick security only
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    monkeypatch.setenv("FAKE_RATE_LIMITS", "2")
    client = fake_model([tool_turn("submit_plan", {"specialists": ["security"], "briefs": {}}),
                         tool_turn("get_diff"), tool_turn("submit_report", report(sha))])

    async def test(env):
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                              activities=[plan_activity, specialist_activity, verify_and_merge_activity],
                              activity_executor=executor):
                with telemetry.span("review") as root:
                    handle = await start_review(env.client, sha, 120)
                    result = await handle.result()
                history = await handle.fetch_history()
        assert result["status"] == "complete" and result["max_severity"] == "none"
        started = [e.activity_task_started_event_attributes.attempt for e in history.events
                   if e.HasField("activity_task_started_event_attributes")]
        assert started == [1, 3, 1]  # plan, specialist (third attempt), verify/merge
        finished = spans.get_finished_spans()
        assert {s.context.trace_id for s in finished} == {root.context.trace_id}
        attempts = [(s.attributes["temporal.activity"], s.attributes["temporal.attempt"])
                    for s in finished if s.name.startswith("activity ")]
        assert sorted(attempts) == [("plan_activity", 1), ("specialist_activity", 1),
                                    ("specialist_activity", 2), ("specialist_activity", 3),
                                    ("verify_and_merge_activity", 1)]
        assert all(s.parent.span_id == root.context.span_id for s in finished if s.name.startswith("activity "))
        (specialist,) = [s for s in finished if s.name == "specialist security"]
        assert specialist.attributes["specialist.attempt"] == 3
        assert len(client.requests) == 3  # the failed attempts never reached the model
    try:
        in_env(test)
    finally:
        from reviewer import llm
        llm.set_default_max_retries(None)


# docs/TEMPORAL_PLAN.md phase 4: out of credit pauses the agent; `resume` continues it.
POINTER = {"key": "review-x/security/0002-a1.json", "sha256": "abc"}


def out_of_credit_mocks(received):
    """A specialist that runs out of credit on its first call, with a checkpoint to report."""
    plan, specialist, verify_merge = mocked("medium")

    @activity.defn(name="specialist_activity")
    async def broke_then_fine(task: SpecialistTask) -> dict:
        received.append(task.checkpoint)
        if task.checkpoint is None:
            raise ApplicationError("credit balance too low", POINTER, type="OutOfCredits", non_retryable=True)
        return await specialist(task)

    return [plan, broke_then_fine, verify_merge]


def test_out_of_credit_pauses_then_resume_continues_from_the_checkpoint():
    received = []

    async def test(env):
        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                          activities=out_of_credit_mocks(received)):
            handle = await start_review(env.client, SHA, 120)
            await wait_for_status(handle, "awaiting_funds")
            assert sorted(await handle.query(ReviewWorkflow.paused_agents)) == ["compliance", "security"]
            await handle.signal(ReviewWorkflow.resume)  # one signal wakes every paused agent
            report = await handle.result()
            assert report["status"] == "complete"
            assert await handle.query(ReviewWorkflow.paused_agents) == []
    in_env(test)
    # Each of the two specialists ran twice: from scratch, then from the reported checkpoint.
    assert received.count(None) == 2 and received.count(POINTER) == 2


def test_no_top_up_before_the_pause_timeout_makes_the_report_incomplete():
    seen = {}

    async def test(env):
        plan, specialist, _ = out_of_credit_mocks([])

        @activity.defn(name="verify_and_merge_activity")
        async def verify_merge(task: VerifyTask) -> dict:
            seen["results"] = task.results
            return {"status": "incomplete", "commit": task.commit, "max_severity": "none"}

        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[ReviewWorkflow],
                          activities=[plan, specialist, verify_merge]):
            handle = await start_review(env.client, SHA, 120, pause_timeout=60)
            assert (await handle.result())["status"] == "incomplete"
    in_env(test)
    assert {r["stop_reason"] for r in seen["results"]} == {"activity_failed"}
    assert all("no top-up" in r["detail"] and POINTER["key"] in r["detail"] for r in seen["results"])
