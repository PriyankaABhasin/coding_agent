"""Chapter 1, Topic 13: the CLI's complete / incomplete contract, end to end."""

import json

import pytest

from reviewer import run_review
from reviewer.tools import make_reader
from scripts.score import score


@pytest.fixture
def cli_env(target_build, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")  # never used: the fake answers
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))


def diff_then(*responses):
    return [{"text": "Plan: read the diff.", "tool_uses": [{"name": "get_diff", "input": {}}]},
            *responses]


def test_complete_review_scores_against_the_key(target_build, fake_model, cli_env, capsys, tmp_path):
    entry = target_build["by_id"]["sqli"]
    line = entry["expected"][0]["line"]
    evidence = make_reader(entry["sha"], target_build["target"])("app.py").splitlines()[line - 1]
    report = {"commit": entry["sha"], "summary": "Search builds SQL from input.", "findings": [{
        "file": "app.py", "line": line, "severity": "high", "category": "security",
        "title": "SQL injection in patient search", "evidence": evidence.strip(),
        "recommendation": "Use placeholders.", "confidence": 0.95, "cwe": "CWE-89"}]}
    client = fake_model(diff_then({"text": "Submitting.",
                                   "tool_uses": [{"name": "submit_report", "input": report}]}))
    out = tmp_path / "report.json"

    assert run_review.main([entry["sha"], "--out", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "complete" and printed == json.loads(out.read_text())
    # The model saw the real diff of the seed commit.
    assert entry["message"] in client.requests[1]["messages"][-1]["content"][0]["content"]
    result = score(printed["findings"], entry["expected"])
    assert len(result["found"]) == 1 and not result["missed"] and not result["unexpected"]


def test_incomplete_run_never_prints_findings(target_build, fake_model, cli_env, capsys):
    fake_model(diff_then(*[{"text": "More.", "tool_uses": [{"name": "read_file",
                                                            "input": {"path": "app.py"}}]}] * 2))
    sha = target_build["by_id"]["sqli"]["sha"]

    assert run_review.main([sha, "--max-steps", "2"]) == 2
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "incomplete" and printed["stop_reason"] == "max_steps"
    assert "findings" not in printed


def test_bad_sha_is_incomplete_not_a_crash(fake_model, cli_env, capsys):
    client = fake_model([])
    assert run_review.main(["not-a-sha"]) == 2
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "incomplete" and "findings" not in printed
    assert client.requests == []
