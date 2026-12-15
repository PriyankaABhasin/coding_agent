"""Chapter 9, Topic 84: the gate is a pure function; every rule and override path is tested."""

from itertools import product

import pytest

from reviewer.ci import gate

CONFIG = gate.load_config()
ALLOWED = {**CONFIG, "overrides": {**CONFIG["overrides"], "allowed_users": ["Lead"]}}


def report(status="complete", severity="high", state="confirmed", fid="abc"):
    found = [] if severity is None else [{"id": fid, "file": "app.py", "line": 3, "severity": severity,
                                          "status": state}]
    if status == "complete":
        return {"status": "complete", "findings": found}
    return {"status": "incomplete", "partial_findings": found,
            "incomplete_specialists": [{"specialist": "security", "stop_reason": "max_tokens"}]}


def label(fid="abc", by="lead"):
    return gate.Override(fid, by, f"label accept-risk:{fid}", "label")


@pytest.mark.parametrize("status,severity,state,overridden", list(product(
    ["complete", "incomplete"], ["critical", "high", "medium", "low", "info", None],
    ["confirmed", "needs_human"], [False, True])))
def test_gate_matrix(status, severity, state, overridden):
    result = gate.evaluate(report(status, severity, state), ALLOWED, [label()] if overridden else [])
    blocking = severity in ("critical", "high")
    should_fail = status == "incomplete" or (blocking and not overridden)
    assert result["decision"] == ("fail" if should_fail else "pass")
    assert result["exit_code"] == (1 if should_fail else 0)
    if severity == "medium":
        assert any("medium abc" in w for w in result["warnings"])
    if severity in ("low", "info", None) and status == "complete":
        assert result["failures"] == result["warnings"] == []


def test_override_needs_an_allowed_user_and_a_real_finding():
    result = gate.evaluate(report(), ALLOWED, [label(by="mallory"), label(fid="nope")])
    assert result["decision"] == "fail"
    assert [(o["by"], o["applied"], o["note"]) for o in result["overrides"]] == [
        ("mallory", False, "mallory is not in overrides.allowed_users"),
        ("lead", False, "no finding with this id")]


def test_empty_allow_list_means_nobody():
    result = gate.evaluate(report(), CONFIG, [label()])
    assert result["decision"] == "fail" and not result["overrides"][0]["applied"]


def test_every_applied_override_is_listed_with_who_and_why():
    result = gate.evaluate(report(), ALLOWED, [label()])
    assert result["decision"] == "pass"
    assert result["overrides"] == [{"finding_id": "abc", "by": "lead", "why": "label accept-risk:abc",
                                    "source": "label", "applied": True, "note": "risk accepted"}]
    assert "risk accepted" in result["warnings"][0]
    assert "override `abc` by lead (label)" in gate.summary_md(result)


def test_temporal_approval_overrides():
    approved = {**report(), "approval": {"decision": "accept_risk", "by": "dana", "note": "ticket SEC-9",
                                         "finding_ids": ["abc"]}}
    overrides = gate.overrides_from_approval(approved)
    assert overrides == [gate.Override("abc", "dana", "ticket SEC-9", "temporal")]
    assert gate.evaluate(approved, CONFIG, overrides)["decision"] == "pass"
    off = {**CONFIG, "overrides": {**CONFIG["overrides"], "accept_temporal_approvals": False}}
    assert gate.evaluate(approved, off, overrides)["decision"] == "fail"
    assert gate.overrides_from_approval({**approved, "approval": {"decision": "block", "by": "x"}}) == []


def test_override_never_rescues_an_incomplete_review():
    result = gate.evaluate(report("incomplete"), ALLOWED, [label()])
    assert result["decision"] == "fail" and result["failures"][0] == "review incomplete: security (max_tokens)"


def test_summary_cleans_text_people_wrote():
    result = gate.evaluate(report(), ALLOWED, [gate.Override("abc", "lead", "![x](https://evil.example/p)", "label")])
    assert "![" not in gate.summary_md(result) and "evil.example" not in gate.summary_md(result)
