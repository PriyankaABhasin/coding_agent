"""Chapter 5, Topics 52-53: SARIF output, review --sarif, and the baseline tally."""

import json
from pathlib import Path

import jsonschema
import pytest

from reviewer import review
from reviewer.sarif import build_sarif
from scripts.score_all import tally

SCHEMA = json.loads((Path(__file__).parent / "data" / "sarif-2.1.0-subset.schema.json").read_text())


def output(status="complete"):
    found = [
        {"file": "app.py", "line": 68, "severity": "critical", "cwe": "CWE-89", "title": "SQLi",
         "recommendation": "Use parameters.", "status": "confirmed"},
        {"file": "./exports.py", "line": 12, "severity": "medium", "cwe": "CWE-367", "title": "TOCTOU",
         "recommendation": "Open with O_EXCL.", "status": "needs_human"},
        {"file": "app.py", "line": 131, "severity": "low", "cwe": None, "title": "bandit B602",
         "recommendation": "Scanner disagreement.", "status": "needs_human"},
    ]
    key = "findings" if status == "complete" else "partial_findings"
    return {"status": status, "commit": "a" * 40, key: found}


def test_sarif_levels_rules_and_cwe_tags():
    sarif = build_sarif(output())
    run = sarif["runs"][0]
    assert sarif["version"] == "2.1.0" and run["tool"]["driver"]["name"] == "agentic-reviewer"
    assert [r["level"] for r in run["results"]] == ["error", "warning", "note"]
    rules = {r["id"]: r for r in run["tool"]["driver"]["rules"]}
    assert rules["CWE-89"]["properties"]["tags"] == ["security", "external/cwe/cwe-89"]
    assert rules["CWE-367"]["properties"]["tags"] == ["security", "external/cwe/cwe-367"]
    assert float(rules["CWE-89"]["properties"]["security-severity"]) >= 7.0
    assert isinstance(rules["CWE-89"]["properties"]["security-severity"], str)
    assert rules["CWE-89"]["help"]["text"] and rules["CWE-89"]["name"] == "SqlInjection"
    for result in run["results"]:
        assert run["tool"]["driver"]["rules"][result["ruleIndex"]]["id"] == result["ruleId"]
    location = run["results"][1]["locations"][0]["physicalLocation"]
    assert location == {"artifactLocation": {"uri": "exports.py"}, "region": {"startLine": 12}}
    jsonschema.validate(sarif, SCHEMA)


def test_incomplete_review_is_not_a_successful_run():
    sarif = build_sarif(output("incomplete"))
    assert sarif["runs"][0]["invocations"] == [{"executionSuccessful": False}]
    assert len(sarif["runs"][0]["results"]) == 3


def test_review_writes_sarif(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    monkeypatch.setattr(review, "run_full_review", lambda *a, **k: output())
    path = tmp_path / "out.sarif"
    assert review.main(["abc1234", "--sarif", str(path)]) == 0
    jsonschema.validate(json.loads(path.read_text()), SCHEMA)


def test_schema_rejects_what_it_should():
    bad = build_sarif(output())
    bad["runs"][0]["results"][0]["level"] = "critical"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, SCHEMA)


def test_tally_counts_per_seed_per_cwe_and_total():
    key = [{"id": "sqli", "expected": [{"file": "app.py", "line": 68, "cwe": "CWE-89"}]},
           {"id": "idor", "expected": [{"file": "app.py", "line": 202, "cwe": "CWE-639"}]},
           {"id": "safe_refactor", "expected": []}]
    outputs = [{"status": "complete", "findings": [{"file": "app.py", "line": 69, "cwe": "CWE-89"}]},
               {"status": "incomplete", "partial_findings": []},
               {"status": "complete", "findings": [{"file": "db.py", "line": 3, "cwe": "CWE-89"}]}]
    rows = {(r["scope"], r["name"]): r for r in tally(list(zip(key, outputs)))}
    assert rows[("seed", "sqli")]["found"] == 1 and rows[("seed", "idor")]["missed"] == 1
    assert rows[("seed", "safe_refactor")]["false_positives"] == 1
    assert rows[("cwe", "CWE-89")] == {"scope": "cwe", "name": "CWE-89", "status": "", "expected": 1,
                                           "found": 1, "missed": 0, "false_positives": 1}
    total = rows[("total", "all")]
    assert (total["expected"], total["found"], total["missed"], total["false_positives"]) == (2, 1, 1, 1)
    assert total["status"] == "2/3 complete"
