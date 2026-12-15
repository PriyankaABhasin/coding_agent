"""Chapter 9, Topic 82: Bitbucket Code Insights payloads, the pipeline proxy and batching."""

import pytest

from reviewer.ci import bitbucket, gate
from tests.test_ci_github import FakeHTTP, finding


@pytest.fixture(autouse=True)
def pipeline_env(monkeypatch):
    monkeypatch.setenv("BITBUCKET_WORKSPACE", "clinic")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "app")
    monkeypatch.delenv("BITBUCKET_ACCESS_TOKEN", raising=False)


def test_report_then_annotations_in_batches_of_100_through_the_proxy():
    report = {"status": "complete", "max_severity": "critical",
              "findings": [finding(i, "critical" if i == 0 else "medium") for i in range(250)]}
    result = gate.evaluate(report, gate.load_config())
    http = FakeHTTP()
    sent = bitbucket.publish_insights("abc123", report, result, send=http)
    url = "http://api.bitbucket.org/2.0/repositories/clinic/app/commit/abc123/reports/agentic-review"
    put, *posts = http.calls
    assert sent == 4 and put[0:2] == ("PUT", url)
    assert [(m, u, len(b)) for m, u, b in posts] == [("POST", f"{url}/annotations", n) for n in (100, 100, 50)]
    body = put[2]
    assert (body["report_type"], body["result"]) == ("SECURITY", "FAILED")
    data = {d["title"]: (d["type"], d["value"]) for d in body["data"]}
    assert data["Status"] == ("TEXT", "complete") and data["Max severity"] == ("TEXT", "critical")
    assert data["Findings"] == ("NUMBER", 250) and data["Critical"] == ("NUMBER", 1) and data["Medium"][1] == 249
    note = posts[0][2][0]
    assert note == {"external_id": "agentic-review-id0", "annotation_type": "VULNERABILITY", "severity": "CRITICAL",
                    "path": "app.py", "line": 1, "summary": "critical: t0", "details": "x. Fix: y"}


def test_every_insights_call_goes_through_the_pipeline_proxy():
    calls = []

    def send(method, url, headers=None, body=None, proxy=None):
        calls.append((url, proxy, headers))

    report = {"status": "complete", "max_severity": "none", "findings": [finding(0, "low")]}
    bitbucket.publish_insights("abc123", report, gate.evaluate(report, gate.load_config()), send=send)
    assert all(u.startswith("http://api.bitbucket.org/2.0/") and p == "http://localhost:29418" and h == {}
               for u, p, h in calls)


def test_pr_comment_is_skipped_with_a_warning_without_a_token(capsys):
    report = {"status": "complete", "findings": []}
    done = bitbucket.publish(report, {"head": "abc123", "pr": "9"}, gate.evaluate(report, gate.load_config()),
                             send=FakeHTTP())
    assert done[-1] == "comment skipped (no token)"
    assert "BITBUCKET_ACCESS_TOKEN" in capsys.readouterr().err


def test_pr_comment_upsert_with_a_token(monkeypatch):
    monkeypatch.setenv("BITBUCKET_ACCESS_TOKEN", "t0ken")
    calls = []
    page2 = "https://api.bitbucket.org/2.0/next-page"

    def send(method, url, headers=None, body=None, proxy=None):
        calls.append((method, url, headers, body, proxy))
        if method == "GET":
            return {"values": [{"id": 1, "content": {"raw": "hi"}}], "next": page2} if url != page2 else \
                {"values": [{"id": 42, "content": {"raw": f"{bitbucket.MARKER}\nold"}}]}

    assert bitbucket.upsert_comment("9", "new", "t0ken", send) == "updated"
    method, url, headers, body, proxy = calls[-1]
    assert (method, url) == ("PUT", "https://api.bitbucket.org/2.0/repositories/clinic/app/pullrequests/9/comments/42")
    assert headers == {"Authorization": "Bearer t0ken"} and proxy is None
    assert body == {"content": {"raw": f"{bitbucket.MARKER}\nnew"}}
