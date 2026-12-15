"""Chapter 2, Topic 19: duplicate findings merge; disagreement is flagged."""

from reviewer.merge import merge


def f(file, line, severity="high", category="security", source="security", **extra):
    return {"file": file, "line": line, "severity": severity, "category": category,
            "source": source, "title": f"{file}:{line}", **extra}


def test_same_file_within_three_lines_is_one_finding():
    result = merge([f("app.py", 29, "high", "security", "security"),
                    f("app.py", 31, "medium", "compliance", "compliance")])
    assert len(result["findings"]) == 1
    merged = result["findings"][0]
    assert merged["severity"] == "high" and merged["line"] == 29
    assert merged["categories"] == ["compliance", "security"]
    assert merged["sources"] == ["compliance", "security"]
    assert merged["severity_disagreement"] is True and merged["merged_from"] == 2
    assert "source" not in merged


def test_higher_severity_wins_whichever_comes_first():
    result = merge([f("app.py", 10, "low"), f("app.py", 12, "critical", title="real one")])
    assert result["findings"][0]["severity"] == "critical"
    assert result["findings"][0]["title"] == "real one"


def test_far_apart_or_different_files_stay_separate():
    result = merge([f("app.py", 10), f("app.py", 14), f("config.py", 10)])
    assert len(result["findings"]) == 3
    assert not any(x["severity_disagreement"] for x in result["findings"])


def test_agreeing_duplicates_are_not_flagged():
    merged = merge([f("app.py", 5, source="security"), f("app.py", 5, source="compliance")])
    assert merged["findings"][0]["severity_disagreement"] is False


def test_confirmed_status_wins_and_max_severity():
    result = merge([f("a.py", 1, "medium", status="needs_human"),
                    f("a.py", 2, "low", status="confirmed"), f("b.py", 1, "low")])
    assert result["findings"][0]["status"] == "confirmed"
    assert result["max_severity"] == "medium"
    assert merge([]) == {"findings": [], "max_severity": "none"}


def test_findings_are_sorted_highest_severity_first():
    result = merge([f("a.py", 1, "low"), f("b.py", 1, "critical"), f("c.py", 1, "medium")])
    assert [x["severity"] for x in result["findings"]] == ["critical", "medium", "low"]
