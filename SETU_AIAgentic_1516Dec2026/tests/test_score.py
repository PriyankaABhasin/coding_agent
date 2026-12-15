"""Chapter 0 (course setup): scripts/score.py matching rules."""

from scripts.score import same_file, score

EXPECTED = [
    {"file": "app.py", "line": 68, "cwe": "CWE-89", "severity": "high", "note": ""},
    {"file": "config.py", "line": 19, "cwe": "CWE-798", "severity": "high", "note": ""},
]


def finding(file, line, severity="high"):
    return {"file": file, "line": line, "severity": severity, "title": "t"}


def test_match_within_three_lines_and_same_file():
    result = score([finding("app.py", 71), finding("config.py", 23)], EXPECTED)
    assert [item["cwe"] for item, _ in result["found"]] == ["CWE-89"]
    assert [item["cwe"] for item in result["missed"]] == ["CWE-798"]
    assert result["unexpected"] == [finding("config.py", 23)]


def test_each_finding_matches_at_most_one_expected_item():
    two = EXPECTED[:1] + [{**EXPECTED[0], "line": 70, "cwe": "CWE-532"}]
    result = score([finding("app.py", 69)], two)
    assert len(result["found"]) == 1 and len(result["missed"]) == 1


def test_negative_control_everything_is_unexpected():
    result = score([finding("db.py", 5)], [])
    assert result["found"] == [] and result["missed"] == []
    assert len(result["unexpected"]) == 1


def test_path_normalisation_and_missing_line():
    assert same_file("./app.py", "app.py")
    assert same_file("/tmp/work/target/app.py", "app.py")
    assert not same_file("myapp.py", "app.py")
    assert score([{"file": "app.py", "line": None}], EXPECTED[:1])["missed"]
