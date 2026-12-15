"""Chapter 9, Topic 82: the GitHub adapter, with HTTP replaced by a recorder."""

from reviewer.ci import gate, github


class FakeHTTP:
    """Records (method, url, body); answers GETs from `pages` (url prefix -> list of pages)."""

    def __init__(self, pages=None):
        self.calls, self.pages = [], pages or {}

    def __call__(self, method, url, headers=None, body=None, proxy=None):
        self.calls.append((method, url, body))
        if method == "GET":
            for prefix, pages in self.pages.items():
                if url.startswith(prefix):
                    page = int(url.split("&page=")[1]) if "&page=" in url else 1
                    return pages[page - 1] if page <= len(pages) else []
            return []
        return {"id": 77}


API = "https://api.github.com/repos/o/r"


def finding(i, severity="high"):
    return {"id": f"id{i}", "file": "app.py", "line": i + 1, "severity": severity, "title": f"t{i}",
            "evidence": "x", "recommendation": "y", "status": "confirmed"}


def test_comment_upsert_edits_instead_of_duplicating(monkeypatch):
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    others = [{"id": n, "body": "LGTM"} for n in range(100)]  # a full first page, ours on page 2
    http = FakeHTTP({f"{API}/issues/5/comments": [others, [{"id": 999, "body": f"{github.MARKER}\nold"}]]})
    assert github.upsert_comment("o/r", 5, "new body", "tok", http) == "updated"
    assert http.calls[-1] == ("PATCH", f"{API}/issues/comments/999", {"body": f"{github.MARKER}\nnew body"})
    assert not [c for c in http.calls if c[0] == "POST"]


def test_comment_is_created_once_when_none_exists():
    http = FakeHTTP({f"{API}/issues/5/comments": [[{"id": 1, "body": "LGTM"}]]})
    assert github.upsert_comment("o/r", 5, "body", "tok", http) == "created"
    assert http.calls[-1][0:2] == ("POST", f"{API}/issues/5/comments")
    assert http.calls[-1][2]["body"].startswith(github.MARKER)


def test_check_run_annotations_are_batched_by_50():
    report = {"status": "complete", "findings": [finding(i) for i in range(120)]}
    result = gate.evaluate(report, gate.load_config())
    http = FakeHTTP()
    github.create_check_run("o/r", "head123", report, result, "tok", http)
    (create, *updates) = http.calls
    assert create[0:2] == ("POST", f"{API}/check-runs")
    assert create[2]["head_sha"] == "head123" and create[2]["conclusion"] == "failure"
    assert create[2]["status"] == "completed" and create[2]["output"]["summary"].startswith("**Gate: FAIL**")
    assert [len(c[2]["output"]["annotations"]) for c in [create, *updates]] == [50, 50, 20]
    assert all(u[0:2] == ("PATCH", f"{API}/check-runs/77") for u in updates)
    first = create[2]["output"]["annotations"][0]
    assert first == {"path": "app.py", "start_line": 1, "end_line": 1, "annotation_level": "failure",
                     "title": "high: t0", "message": "x. Fix: y. Finding id: id0"}


def test_label_overrides_name_who_applied_them_and_drop_removed_labels():
    events = [{"event": "labeled", "label": {"name": "accept-risk:aaa"}, "actor": {"login": "lead"},
               "created_at": "2026-12-01T10:00:00Z"},
              {"event": "labeled", "label": {"name": "accept-risk:bbb"}, "actor": {"login": "lead"}},
              {"event": "unlabeled", "label": {"name": "accept-risk:bbb"}, "actor": {"login": "lead"}},
              {"event": "labeled", "label": {"name": "bug"}, "actor": {"login": "x"}}]
    http = FakeHTTP({f"{API}/issues/5/events": [events]})
    assert github.label_overrides("o/r", 5, "tok", "accept-risk:", http) == [
        gate.Override("aaa", "lead", "label accept-risk:aaa applied 2026-12-01T10:00:00Z", "label")]


def test_publish_needs_a_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    http = FakeHTTP()
    assert github.publish({}, {"repo": "o/r", "pr": 5, "head": "h"}, {}, send=http) == \
        ["GITHUB_TOKEN not set: nothing published"]
    assert http.calls == []
