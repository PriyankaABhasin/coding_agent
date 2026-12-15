"""Chapter 2, Topics 16 and 22: specialists are isolated; the review fails closed."""

import argparse
import json

import pytest

from reviewer import review as review_module
from reviewer.review import options_from_args, run_full_review
from reviewer.specialists import run_specialist
from tests.helpers import finding_at, report, tool_turn, verdict


@pytest.fixture
def secret(target_build):
    sha = target_build["by_id"]["secret"]["sha"]
    key = finding_at(target_build, "secret", 0)                      # config.py, CWE-798
    # Chapter 5: the checker's rubric sets severity; "reachable without login" lifts
    # CWE-532 from medium to high, so the two specialists still disagree.
    logged = finding_at(target_build, "secret", 1, severity="high", category="security",
                        severity_factors={"requires_login": False})
    compliance = finding_at(target_build, "secret", 1, severity="medium",
                            recommendation="Log only that the key is set (LOG-2).",
                            controls=[{"framework": "INTERNAL", "id": "LOG-2"}])  # Chapter 8
    return sha, key, logged, compliance


def happy_script(sha, key, logged, compliance):
    return [tool_turn("submit_plan", {"specialists": ["security", "compliance"], "briefs": {}}),
            tool_turn("get_diff"), tool_turn("submit_report", report(sha, key, logged)),
            tool_turn("search_controls", {"query": "secrets in logs", "framework": "INTERNAL"}),
            tool_turn("submit_report", report(sha, compliance)),
            verdict(), verdict(), verdict()]


def test_complete_review_merges_duplicates(target_build, fake_model, secret):
    sha, *found = secret
    client = fake_model(happy_script(sha, *found))
    out = run_full_review(sha, options=review_module.RunOptions(repo=target_build["target"]))
    assert out["status"] == "complete" and out["max_severity"] == "high"
    assert sorted(f["file"] for f in out["findings"]) == ["app.py", "config.py"]
    logged = next(f for f in out["findings"] if f["file"] == "app.py")
    assert logged["sources"] == ["compliance", "security"]
    assert logged["categories"] == ["compliance", "security"]
    assert logged["severity_disagreement"] is True and logged["status"] == "confirmed"
    assert len(client.requests) == 8


def test_specialists_get_fresh_context_and_their_own_tools(target_build, fake_model, secret):
    sha, *found = secret
    client = fake_model(happy_script(sha, *found))
    run_full_review(sha, options=review_module.RunOptions(repo=target_build["target"]))
    security_first, compliance_first = client.requests[1], client.requests[3]
    assert [t["name"] for t in security_first["tools"]] == \
        ["get_diff", "read_file", "search_code", "find_callers", "submit_report"]
    assert [t["name"] for t in compliance_first["tools"]] == \
        ["get_diff", "read_file", "search_controls", "submit_report"]
    assert len(compliance_first["messages"]) == 1  # nothing from the security run
    assert "Brief from the planner" in compliance_first["messages"][0]["content"]


def test_one_specialist_incomplete_makes_the_review_incomplete(target_build, fake_model, secret,
                                                             monkeypatch, capsys):
    sha, key, logged, _ = secret
    fake_model([tool_turn("submit_plan", {"specialists": ["security", "compliance"], "briefs": {}}),
                tool_turn("submit_report", report(sha, key, logged)),
                "I checked the logging and it all looks fine.",
                verdict(), verdict()])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    assert review_module.main([sha]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "incomplete" and "findings" not in out
    assert out["incomplete_specialists"] == [{"specialist": "compliance",
                                              "stop_reason": "stopped_without_report",
                                              "detail": "model stop_reason=end_turn"}]
    assert len(out["partial_findings"]) == 2


def test_compliance_must_cite_a_policy_section(target_build, fake_model, secret):
    """Chapter 2's rule, kept behind --get-policy (Chapter 8)."""
    sha, _, _, compliance = secret
    uncited = {**compliance, "recommendation": "Do not log secrets.", "controls": None}
    client = fake_model([tool_turn("submit_report", report(sha, uncited))] * 2)
    result = run_specialist("compliance", sha, "", options=review_module.RunOptions(
        repo=target_build["target"], get_policy=True))
    assert [t["name"] for t in client.requests[0]["tools"]] == \
        ["get_diff", "read_file", "get_policy", "submit_report"]
    assert result["stop_reason"] == "invalid_report"
    assert "findings[0].recommendation must cite a policy section ID" in result["detail"]


def test_review_token_ceiling(target_build, fake_model, secret):
    sha, *_ = secret
    fake_model([tool_turn("submit_plan", {"specialists": ["security", "compliance"], "briefs": {}}),
                tool_turn("get_diff")])
    out = run_full_review(sha, options=review_module.RunOptions(repo=target_build["target"]),
                          ceiling=20)
    assert out["status"] == "incomplete"
    reasons = {s["specialist"]: s["stop_reason"] for s in out["incomplete_specialists"]}
    assert reasons == {"security": "max_tokens", "compliance": "review_token_ceiling"}


def test_break_flags():
    def opts(**kw):
        return options_from_args(argparse.Namespace(**{"break_mode": None, "no_loop_guard": False, **kw}))
    assert (opts().caps, opts().trim, opts().bare_policy_miss, opts().loop_guard) == (None, True, False, True)
    loop = opts(break_mode="loop")
    assert loop.bare_policy_miss and not loop.loop_guard and loop.get_policy  # Chapter 8
    overflow = opts(break_mode="overflow")
    assert overflow.caps is False and overflow.trim is False and overflow.loop_guard
    assert not opts(no_loop_guard=True).loop_guard
