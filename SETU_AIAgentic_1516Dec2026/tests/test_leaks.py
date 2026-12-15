"""Chapter 7, Topic 62: no seeded name, patient ref, e-mail or key leaves the process.

A full review of the last seed (patient_ref): the model reads the diff, the
demo patients in db.py, the payments key in config.py and greps for patient
refs. Everything the FakeClient was sent, every span, every log record and
the final report are then searched for the seeded values.
"""

import json
import logging

from reviewer import telemetry
from reviewer.review import run_full_review
from reviewer.specialists import RunOptions
from reviewer.tools import make_reader
from tests.helpers import report, tool_turn
from tests.test_redact import KEY, SEEDED


def test_nothing_seeded_leaks(target_build, fake_model, spans, caplog, monkeypatch):
    monkeypatch.setenv("TRACE_CONTENT", "on")  # prompts and completions go into spans too
    sha = target_build["by_id"]["patient_ref"]["sha"]
    reads = [tool_turn("get_diff"), tool_turn("read_file", {"path": "db.py"}),
             tool_turn("read_file", {"path": "config.py"}), tool_turn("search_code", {"pattern": "CLN-10"})]
    client = fake_model([tool_turn("submit_plan", {"specialists": ["security", "compliance"], "briefs": {}}),
                         *reads, tool_turn("submit_report", report(sha)),
                         *reads[:2], tool_turn("submit_report", report(sha))])
    with caplog.at_level(logging.INFO):
        logging.getLogger("reviewer.review").info("reviewing a commit that stores %s", KEY)
        out = run_full_review(sha, options=RunOptions(repo=target_build["target"]))
    assert out["status"] == "complete" and not client.script  # every scripted turn was used

    # The seeded values really were in what the tools read...
    read = make_reader(sha, target_build["target"])
    assert all(v in read("db.py") for v in ("Ada Example", "CLN-104233", "ada@example.test"))
    assert KEY in read("config.py")
    sent = json.dumps(client.requests + client.count_requests, default=str)
    assert "<PATIENT_ID_" in sent and "<SECRET_" in sent and "<PERSON_" in sent
    # ...and none of them got out.
    channels = {"model requests": sent,
                "span attributes": json.dumps([dict(s.attributes) for s in spans.get_finished_spans()],
                                              default=str),
                "log records": " ".join(r.getMessage() for r in caplog.records),
                "report": json.dumps(out)}
    for channel, text in channels.items():
        assert not [v for v in SEEDED if v in text], channel
    assert any("gen_ai.prompt" in s.attributes for s in spans.get_finished_spans())
    assert telemetry.content_on()
