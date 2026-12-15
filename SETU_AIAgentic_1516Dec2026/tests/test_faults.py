"""Chapter 6, Topic 59: each BREAK=mystery fault is applied, and recorded only for the trainer."""

import pytest

from reviewer import faults, harness, planner, specialists, tools, verifier
from tests.helpers import tool_turn, verdict

TOOL = harness.Tool("read_file", "Read a file at the commit.", {"type": "object", "properties": {}}, str)


def check_vague(target_build, fake_model):
    registry = harness.Registry()
    registry.register(TOOL)
    assert registry.specs()[0]["description"] == "Tool."


def check_uncapped(target_build, fake_model):
    sha = target_build["by_id"]["vendored"]["sha"]
    read_file = next(t for t in specialists.make_tools(sha, target_build["target"]) if t.name == "read_file")
    text = read_file.fn(path="vendor/icd10_codes.py")  # ~6,000 lines
    assert len(text) > 50 * tools.MAX_CHARS and "more lines" not in text


def check_verifier(target_build, fake_model):
    fake_model([verdict("confirmed", 0.95)])
    assert verifier.ask_verifier("claim", "code")["verdict"] == "rejected"


def check_planner(target_build, fake_model):
    sha = target_build["by_id"]["pii_log"]["sha"]  # routing rules would add compliance
    fake_model([tool_turn("submit_plan", {"specialists": ["security", "compliance"], "briefs": {}})])
    plan = planner.plan_review(sha, target_build["target"])
    assert plan["specialists"] == ["security"] and "compliance" not in plan["briefs"]


def check_trimming(target_build, fake_model):
    messages = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(i), "content": "x"}]}
                for i in range(8)]
    harness.trim_context(messages, {}, keep=1)
    assert all(m["content"][0]["content"] == "x" for m in messages)


CHECKS = {"vague_tool_descriptions": check_vague, "read_file_uncapped": check_uncapped,
          "verifier_rejects_everything": check_verifier, "planner_never_sends_compliance": check_planner,
          "trimming_disabled": check_trimming}


@pytest.mark.parametrize("name", sorted(faults.FAULTS))
def test_each_fault_is_applied_and_recorded(name, target_build, fake_model, monkeypatch, tmp_path):
    answer = tmp_path / "mystery_answer.txt"
    faults.apply(name, monkeypatch.setattr, answer, seed="42")
    CHECKS[name](target_build, fake_model)
    assert answer.read_text().startswith(f"fault: {name}\nseed: 42\n")


def test_every_fault_has_a_check():
    assert set(CHECKS) == set(faults.FAULTS)


def test_from_env_is_seeded_and_silent(monkeypatch, tmp_path, capsys):
    answer = tmp_path / "answer.txt"
    faults.from_env(monkeypatch.setattr, answer)
    assert not answer.exists()  # BREAK not set: nothing happens
    monkeypatch.setenv("BREAK", "mystery")
    monkeypatch.setenv("MYSTERY_SEED", "4")
    faults.from_env(monkeypatch.setattr, answer)
    assert answer.read_text().startswith(f"fault: {faults.choose('4')}\n")
    assert capsys.readouterr() == ("", "")
    assert len({faults.choose(str(seed)) for seed in range(50)}) == 5  # every fault is reachable
