"""Chapter 8, Topic 75: erase_subject on the local span file, the registry and the other stores (mocked)."""

import json

import pytest

from reviewer import subjects, telemetry
from scripts import erase_subject


@pytest.fixture
def stores(tmp_path, monkeypatch):
    spans, registry = tmp_path / "spans.jsonl", tmp_path / "subjects.jsonl"
    monkeypatch.setenv("TRACE_FILE", str(spans))
    monkeypatch.setenv("SUBJECTS_FILE", str(registry))
    monkeypatch.setenv("DATABASE_URL", "")  # memory store: skipped, not failed
    telemetry.use_exporters([telemetry.JsonLinesExporter(spans)])
    for tag in ("T-1", None):
        with telemetry.span("review", subjects.attributes(tag)):
            if tag:
                subjects.record(tag, "trace", telemetry.current_trace_id())
            with telemetry.span("specialist compliance"):
                pass
    return spans, registry


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_erases_whole_tagged_traces_and_keeps_the_rest(stores, capsys):
    spans, registry = stores
    tagged = {r["trace_id"] for r in lines(spans) if r["attributes"].get("subject.tag") == "T-1"}
    assert erase_subject.main(["--tag", "T-1"]) == 0
    left = lines(spans)
    assert len(left) == 2 and not tagged & {r["trace_id"] for r in left}  # child span went too
    assert not registry.exists() or "T-1" not in registry.read_text()
    out = capsys.readouterr().out
    assert "spans     found   2  deleted   2  remaining   0  OK" in out
    assert "memory    skipped" in out and "langfuse  skipped" in out


def test_dry_run_deletes_nothing(stores):
    spans, registry = stores
    before = spans.read_text()
    report = erase_subject.erase("T-1", dry=True)
    assert spans.read_text() == before and "T-1" in registry.read_text()
    assert report[0] == {"store": "spans", "found": 2, "deleted": 0, "remaining": 2}


def test_langfuse_gets_one_bulk_delete_and_is_verified(stores, monkeypatch):
    calls = []

    def call(method, path, params=None, body=None):
        calls.append((method, path, body or params))
        return {"data": []}

    monkeypatch.setattr(erase_subject.langfuse_api, "configured", lambda: True)
    monkeypatch.setattr(erase_subject.langfuse_api, "call", call)
    trace = subjects.refs("T-1", "trace")[0]
    report = {r["store"]: r for r in erase_subject.erase("T-1")}
    assert calls[0] == ("DELETE", "/api/public/traces", {"traceIds": [trace]})
    assert calls[1][:2] == ("GET", "/api/public/v2/observations") and calls[1][2]["traceId"] == trace
    assert report["langfuse"]["remaining"] == 0


def test_temporal_without_the_cli_prints_the_commands(stores, monkeypatch):
    subjects.record("T-1", "workflow", "review-abc1234")
    monkeypatch.setattr(erase_subject.shutil, "which", lambda name: None)
    report = {r["store"]: r for r in erase_subject.erase("T-1")}
    assert report["temporal"]["manual"] == ["temporal workflow delete --workflow-id review-abc1234"]
    assert "registry" not in report  # not clean yet: the registry keeps the IDs for the next run


def test_tags_are_validated():
    with pytest.raises(ValueError):
        subjects.check("Maria Ortega")  # spaces: and a name is the wrong kind of tag anyway
    assert subjects.attributes(None) == {}
    assert subjects.attributes("T-1")["langfuse.trace.tags"] == ["subject:T-1"]
