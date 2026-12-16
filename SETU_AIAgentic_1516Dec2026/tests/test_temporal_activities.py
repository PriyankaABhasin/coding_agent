"""Chapter 3, Topics 29 and 30: activity error mapping and the rate-limit lab aid.

These need no Temporal server: ActivityEnvironment runs one activity in-process.
"""

import dataclasses

import pytest
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from reviewer import llm
from reviewer.temporal import activities
from reviewer.temporal.activities import SimulatedRateLimit, SpecialistTask
from tests.helpers import api_error


@pytest.fixture(autouse=True)
def _reset_retries():
    yield
    llm.set_default_max_retries(None)


@pytest.mark.parametrize("name, status", [("AuthenticationError", 401), ("BadRequestError", 400)])
def test_unfixable_api_errors_become_non_retryable(name, status):
    def fails():
        raise api_error(name, "nope", status)

    with pytest.raises(ApplicationError) as caught:
        activities._call(fails)
    assert caught.value.non_retryable and caught.value.type == name


def test_other_errors_stay_retryable():
    def rate_limited():
        raise api_error("RateLimitError", "slow down", 429)

    import anthropic
    with pytest.raises(anthropic.RateLimitError):
        activities._call(rate_limited)


def test_activities_turn_sdk_retries_off(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    activities._call(lambda: None)
    assert llm.get_client().max_retries == 0


@pytest.mark.parametrize("attempt, raises", [(1, True), (2, True), (3, False)])
def test_fake_rate_limits_lab_aid(attempt, raises, monkeypatch):
    monkeypatch.setenv("FAKE_RATE_LIMITS", "2")
    monkeypatch.setattr(activities, "run_specialist", lambda *a, **k: {"specialist": "security"})
    env = ActivityEnvironment()
    env.info = dataclasses.replace(env.info, attempt=attempt)
    task = SpecialistTask("security", "abc1234", "")
    if raises:
        with pytest.raises(SimulatedRateLimit, match=f"attempt {attempt}"):
            env.run(activities.specialist_activity, task)
    else:
        assert env.run(activities.specialist_activity, task) == {"specialist": "security"}


def test_specialist_heartbeats_with_the_step_number(monkeypatch):
    beats = []

    def fake_specialist(name, commit, brief, on_step, attempt=1, **_):
        for n in (1, 2, 3):
            on_step(type("Step", (), {"n": n})())
        return {"specialist": name}

    monkeypatch.delenv("FAKE_RATE_LIMITS", raising=False)
    monkeypatch.setattr(activities, "run_specialist", fake_specialist)
    env = ActivityEnvironment()
    env.on_heartbeat = lambda *details: beats.append(details[0])
    env.run(activities.specialist_activity, SpecialistTask("security", "abc1234", ""))
    assert beats == [1, 2, 3]


# docs/TEMPORAL_PLAN.md phases 3-4: out of credit pauses with a checkpoint instead of failing.
BALANCE = "Your credit balance is too low to access the Anthropic API."


def run_security(env, task):
    return env.run(activities.specialist_activity, task)


@pytest.fixture
def security_setup(target_build, monkeypatch, tmp_path):
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("FAKE_RATE_LIMITS", raising=False)
    return target_build["by_id"]["safe_refactor"]["sha"]


def test_out_of_credit_pauses_with_the_latest_checkpoint_then_resumes(security_setup, fake_model):
    from tests.helpers import report, tool_turn

    sha = security_setup
    fake_model([tool_turn("get_diff"), api_error("BadRequestError", BALANCE, 400)])
    env = ActivityEnvironment()
    with pytest.raises(ApplicationError) as caught:
        run_security(env, SpecialistTask("security", sha, ""))
    # Not "BadRequestError": a top-up fixes this, so the workflow must be able to tell the two apart.
    assert caught.value.type == "OutOfCredits" and caught.value.non_retryable
    pointer = caught.value.details[0]
    assert pointer["key"].endswith("0001-a1.json")  # step 1 finished before the money ran out

    client = fake_model([tool_turn("submit_report", report(sha))])  # a new process after the top-up
    result = run_security(ActivityEnvironment(), SpecialistTask("security", sha, "", checkpoint=pointer))
    assert result["stop_reason"] == "submitted" and result["steps"] == 2
    assert len(client.requests) == 1  # only the unfinished step was paid for
    # The model saw the earlier step's tool result, so it really continued the conversation.
    assert any("get_diff" in str(m["content"]) for m in client.requests[0]["messages"])


def test_a_retried_attempt_continues_from_the_dead_attempts_last_heartbeat(security_setup, fake_model):
    from tests.helpers import report, tool_turn

    sha = security_setup
    beats = []
    fake_model([tool_turn("get_diff"), api_error("BadRequestError", BALANCE, 400)])
    first = ActivityEnvironment()
    first.on_heartbeat = lambda *details: beats.append(details)
    with pytest.raises(ApplicationError):
        run_security(first, SpecialistTask("security", sha, ""))
    step, pointer = beats[-1]  # what Temporal would hand the next attempt as heartbeat_details
    assert step == 1 and pointer["key"].endswith("0001-a1.json")

    client = fake_model([tool_turn("submit_report", report(sha))])
    retry = ActivityEnvironment()
    retry.info = dataclasses.replace(retry.info, attempt=2, heartbeat_details=(step, pointer))
    assert run_security(retry, SpecialistTask("security", sha, ""))["stop_reason"] == "submitted"
    assert len(client.requests) == 1


def test_other_errors_do_not_become_out_of_credit():
    def fails():
        raise api_error("BadRequestError", "max_tokens must be positive", 400)

    with pytest.raises(ApplicationError) as caught:
        activities._call(fails)
    assert caught.value.type == "BadRequestError" and caught.value.non_retryable


def test_an_openrouter_402_is_out_of_credit_too():
    def fails():
        raise llm.LLMError(402, "OpenRouter HTTP 402: Insufficient credits")

    with pytest.raises(ApplicationError) as caught:
        activities._call(fails, pointer=lambda: {"key": "k", "sha256": "h"})
    assert caught.value.type == "OutOfCredits" and caught.value.details[0] == {"key": "k", "sha256": "h"}


def test_fake_no_credit_lab_aid_pauses_once_after_the_checkpoint(security_setup, fake_model, monkeypatch):
    from tests.helpers import report, tool_turn

    sha = security_setup
    monkeypatch.setenv("FAKE_NO_CREDIT", "1")
    fake_model([tool_turn("get_diff")])
    with pytest.raises(ApplicationError) as caught:
        run_security(ActivityEnvironment(), SpecialistTask("security", sha, ""))
    assert caught.value.type == "OutOfCredits" and "LAB AID" in str(caught.value)
    pointer = caught.value.details[0]
    # Resumed, the same setting does not fire again: the run gets through.
    fake_model([tool_turn("submit_report", report(sha))])
    result = run_security(ActivityEnvironment(), SpecialistTask("security", sha, "", checkpoint=pointer))
    assert result["stop_reason"] == "submitted"
