"""Chapter 3, Topic 28 (docs/TEMPORAL_PLAN.md phases 1 and 2): a run can stop after any step
and finish from its checkpoint; the checkpoint store never overwrites; an empty balance is
recognised for both providers. No Temporal server needed."""

import json

import pytest

from reviewer import checkpoint, llm
from reviewer.harness import AgentState, Budget, Hooks, make_context, resume_agent, run_agent
from reviewer.schema import SUBMIT_SPEC, make_validator
from tests.helpers import api_error
from tests.test_harness import FILES, GOOD, call, make_registry, submit

SCRIPT = [call("echo", {"text": "one"}), call("echo", {"text": "two"}), submit(GOOD)]


@pytest.fixture(autouse=True)
def _folder(tmp_path, monkeypatch):
    monkeypatch.setenv("CHECKPOINT_DIR", str(tmp_path / "runs"))


def fresh_context():
    return make_context("system", make_registry(), SUBMIT_SPEC, make_validator(FILES.get),
                        Budget(), Hooks())


def test_a_run_resumes_from_any_step_boundary_and_pays_only_for_the_rest(fake_model):
    fake_model(SCRIPT)
    whole = run_agent("system", "review abc1234", make_registry(), SUBMIT_SPEC,
                      make_validator(FILES.get), Budget(), Hooks())
    saved = []
    fake_model(SCRIPT)
    ctx = fresh_context()
    state = AgentState([{"role": "user", "content": "review abc1234"}])
    # json.dumps is the real test that a checkpoint holds plain data only.
    resume_agent(ctx, state, on_checkpoint=lambda c, s: saved.append(json.dumps(checkpoint.dump(c, s))))
    assert len(saved) == 2  # after steps 1 and 2; step 3 submitted, so the run was over

    for index, text in enumerate(saved):
        client = fake_model(SCRIPT[index + 1:])  # a new process: only the unfinished turns remain
        ctx = fresh_context()
        resumed = resume_agent(ctx, checkpoint.load(ctx, json.loads(text)))
        assert resumed.stop_reason == "submitted" and resumed.report == whole.report
        assert resumed.tokens == whole.tokens  # counters carried over, not restarted
        assert len(resumed.steps) == len(whole.steps)
        assert len(client.requests) == len(SCRIPT) - index - 1  # earlier turns were not paid for again


def test_loop_guard_history_survives_a_checkpoint(fake_model):
    fake_model([call("echo", {"text": "x"})])
    ctx = fresh_context()
    state = AgentState([{"role": "user", "content": "go"}])
    saved = {}

    def save_then_crash(c, s):
        saved.update(checkpoint.dump(c, s))
        raise KeyboardInterrupt  # the process dies right after its first checkpoint

    with pytest.raises(KeyboardInterrupt):
        resume_agent(ctx, state, on_checkpoint=save_then_crash)
    restored = fresh_context()
    checkpoint.load(restored, saved)
    assert restored.hooks.history == ctx.hooks.history == ['echo({"text": "x"})']
    assert restored.budget.steps == 1


def test_store_never_overwrites_and_detects_changes():
    first = checkpoint.save("review-abc", "security", "0001", {"version": 1, "n": 1})
    second = checkpoint.save("review-abc", "security", "0002", {"version": 1, "n": 2})
    assert first["key"] != second["key"]
    assert checkpoint.fetch(first)["n"] == 1 and checkpoint.fetch(second)["n"] == 2
    with pytest.raises(ValueError, match="hash"):
        checkpoint.fetch({**first, "sha256": "0" * 64})
    with pytest.raises(ValueError, match="outside"):
        checkpoint.fetch({"key": "../../etc/passwd", "sha256": ""})
    with pytest.raises(ValueError, match="not found"):
        checkpoint.fetch({"key": "review-abc/security/0009.json", "sha256": ""})


def test_load_refuses_an_unknown_version(fake_model):  # fake_model sets the model names
    with pytest.raises(ValueError, match="version"):
        checkpoint.load(fresh_context(), {"version": 99})


@pytest.mark.parametrize("exc, expected", [
    (api_error("BadRequestError", "Your credit balance is too low to access the Anthropic API.", 400), True),
    (llm.LLMError(402, "OpenRouter HTTP 402: Insufficient credits"), True),
    (api_error("BadRequestError", "max_tokens must be positive", 400), False),   # unknown 400: not matched
    (api_error("AuthenticationError", "invalid x-api-key", 401), False),
    (llm.LLMError(429, "OpenRouter HTTP 429: slow down"), False),
    (llm.LLMError(None, "OpenRouter connection failed: timed out"), False),
])
def test_out_of_credit_is_recognised_for_both_providers(exc, expected):
    assert llm.is_out_of_credit(exc) is expected
