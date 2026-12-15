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

    def fake_specialist(name, commit, brief, on_step, attempt=1):
        for n in (1, 2, 3):
            on_step(type("Step", (), {"n": n})())
        return {"specialist": name}

    monkeypatch.delenv("FAKE_RATE_LIMITS", raising=False)
    monkeypatch.setattr(activities, "run_specialist", fake_specialist)
    env = ActivityEnvironment()
    env.on_heartbeat = lambda *details: beats.append(details[0])
    env.run(activities.specialist_activity, SpecialistTask("security", "abc1234", ""))
    assert beats == [1, 2, 3]
