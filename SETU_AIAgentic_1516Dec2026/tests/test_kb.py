"""Chapter 8, Topics 67-70: chunking, search_controls and the citation check (offline)."""

import json

import pytest

from reviewer.kb import chunk, cite, db, retrieve
from reviewer.schema import make_validator
from reviewer.tools import REPO_ROOT

SOURCES = REPO_ROOT / "kb" / "sources"
APP = "log.info('diagnosis=%s', p.diagnosis)\n"
FINDING = {"file": "app.py", "line": 1, "severity": "high", "category": "compliance", "title": "PHI in logs",
           "evidence": "log.info('diagnosis=%s', p.diagnosis)", "recommendation": "Log the ID.",
           "confidence": 0.9, "cwe": "CWE-532"}


# Chunking (Topics 68-69)
def test_every_source_has_a_licence_sidecar():
    for path in chunk.source_files(SOURCES):
        meta = json.loads(path.with_name(path.name + ".meta.json").read_text())
        assert meta["source_url"] and meta["licence"] and "version" in meta, path


def test_one_chunk_per_control_with_metadata():
    chunks = chunk.chunk_sources(SOURCES)
    ids = {(c.framework, c.control_id) for c in chunks}
    assert {("INTERNAL", "LOG-1"), ("GDPR", "Art. 32"), ("HIPAA", "164.312(e)"), ("OWASP-ASVS", "V13.3.1"),
            ("SOC2", "CC6.1")} <= ids
    assert {cid for fw, cid in ids if fw == "HIPAA"} == {f"164.312({x})" for x in "abcde"}
    gdpr = [c for c in chunks if c.control_id == "Art. 33"]
    assert [c.metadata["heading_path"][-1] for c in gdpr] == [f"paragraph {n}" for n in range(1, 6)]
    first = gdpr[0]
    assert first.title.startswith("Notification of a personal data breach") and "2016/679" in first.version
    assert first.metadata["source_url"].startswith("https://") and first.metadata["licence"]
    assert len({c.id for c in chunks}) == len(chunks)  # ids are unique: upsert-safe


def test_long_units_split_at_paragraphs_with_the_id_on_every_piece():
    pieces = chunk.chunk_file(SOURCES / "gdpr" / "article-09.md", max_chars=400)
    para2 = [c for c in pieces if c.metadata["heading_path"][-1] == "paragraph 2"]
    assert len(para2) > 3 and all(c.control_id == "Art. 9" for c in para2)
    assert [c.metadata["piece"] for c in para2] == list(range(1, len(para2) + 1))
    assert all(len(c.text) <= 400 or "\n" not in c.text for c in para2)  # only one point may run over
    assert all(c.text.startswith(("2. ", "(")) for c in para2)  # never cut mid-point
    assert "Art. 9" in para2[-1].embed_text


def test_placeholders_and_notes_are_not_sources(tmp_path):
    (tmp_path / "gdpr").mkdir()
    (tmp_path / "gdpr" / "article-05.md").write_text("PLACEHOLDER: not fetched.\n")
    (tmp_path / "README.md").write_text("# notes\n")
    assert chunk.source_files(tmp_path) == []


def test_fixed_chunks_carry_no_ids():
    fixed = chunk.fixed_chunks(SOURCES, 800)
    assert fixed and all(c.control_id == "" and len(c.text) <= 800 for c in fixed)


# search_controls as a harness tool (Topic 70)
def test_search_controls_records_what_it_returned(fake_kb):
    retrieved = set()
    tool = retrieve.make_search_tool(retrieved)
    out = tool.fn(query="secrets in logs", framework="INTERNAL", k=2)
    assert fake_kb.searches == [("secrets in logs", "INTERNAL", 2)]
    shown = {line[1:].split("]")[0] for line in out.splitlines() if line.startswith("[")}
    assert retrieved == {retrieve.key(*s.split(" ", 1)) for s in shown} and len(retrieved) == 2
    assert ("INTERNAL", "LOG-2") in retrieved
    assert tool.read_only and tool.fn(query="x", framework="PCI").startswith("ERROR: unknown framework")


def test_search_tool_is_given_to_compliance_only():
    from reviewer.specialists import SPECIALISTS

    assert "search_controls" in SPECIALISTS["compliance"]["tools"]
    assert "search_controls" not in SPECIALISTS["security"]["tools"]


# The citation check (Topic 70)
def check(controls, retrieved, known=None):
    validate = cite.require_controls(make_validator({"app.py": APP}.get), retrieved,
                                     known or (lambda: {("INTERNAL", "LOG-1"), ("GDPR", "ART.9")}))
    return validate({"commit": "abc1234", "summary": "s", "findings": [{**FINDING, "controls": controls}]})


def test_citation_rules():
    log1 = {"framework": "INTERNAL", "id": "LOG-1"}
    assert check([log1], {("INTERNAL", "LOG-1")}) == (True, "ok")
    assert check([{"framework": "internal", "id": " LOG-1"}], {("INTERNAL", "LOG-1")})[0]  # normalised
    ok, msg = check(None, set())
    assert not ok and "findings[0].controls: cite at least one control" in msg
    ok, msg = check([], set())
    assert not ok and "cite at least one control" in msg
    ok, msg = check([{"framework": "GDPR", "id": "Art. 9"}], {("INTERNAL", "LOG-1")})
    assert msg == ("findings[0].controls[0]: GDPR Art. 9 was not returned by any search_controls call "
                   "in this review (search for it and read it first)")
    ok, msg = check([log1, {"framework": "HIPAA", "id": "164.308(a)(1)"}], {("INTERNAL", "LOG-1")})
    assert not ok and msg == "findings[0].controls[1]: HIPAA 164.308(a)(1) is not in the knowledge base"


def test_citation_check_without_a_database_trusts_only_search_results():
    def no_db():
        raise db.NoDatabase("down")

    assert check([{"framework": "INTERNAL", "id": "LOG-1"}], {("INTERNAL", "LOG-1")}, no_db)[0]
    ok, msg = check([{"framework": "GDPR", "id": "Art. 9"}], set(), no_db)
    assert "GDPR Art. 9 is not in the knowledge base" in msg


def test_compliance_specialist_rejects_an_unretrieved_control(target_build, fake_model):
    from reviewer.specialists import RunOptions, run_specialist
    from tests.helpers import finding_at, report, tool_turn

    sha = target_build["by_id"]["pii_log"]["sha"]
    found = finding_at(target_build, "pii_log", 0)
    script = [tool_turn("search_controls", {"query": "health data in logs", "framework": "INTERNAL"}),
              tool_turn("submit_report", report(sha, {**found, "controls": [{"framework": "GDPR", "id": "Art. 9"}]})),
              tool_turn("submit_report", report(sha, {**found, "controls": [{"framework": "INTERNAL", "id": "LOG-1"}]}))]
    client = fake_model(script)
    result = run_specialist("compliance", sha, "", options=RunOptions(repo=target_build["target"]))
    assert result["stop_reason"] == "submitted"
    rejection = client.requests[2]["messages"][-1]["content"][0]["content"]
    assert "GDPR Art. 9 was not returned by any search_controls call" in rejection


def test_hipaa_section_numbers_are_not_redacted_as_phones():
    from reviewer import redact

    text = "[HIPAA 164.312(e)] Transmission security; call +44 20 7946 0958"
    out = redact.Redactor().redact(text, "text")
    assert "164.312(e)" in out and "7946" not in out


# Against the real database (skipped without the container)
needs_pgvector = pytest.mark.skipif(not db.available(), reason="pgvector container not reachable")


@pytest.mark.pgvector
@needs_pgvector
def test_ingest_is_idempotent_and_search_finds_the_policy():
    from reviewer.kb import ingest

    retrieve.set_backend(None)
    small = [c for c in chunk.chunk_sources(SOURCES) if c.framework in ("INTERNAL", "SOC2")]
    first = ingest.ingest(small, "kb_test_chunks")
    again = ingest.ingest(small, "kb_test_chunks")
    assert first["rows"] == again["rows"] == len(small) and again["removed"] == 0
    top = retrieve.search_controls("patient diagnosis in the application log", k=3, table="kb_test_chunks")
    assert top[0]["id"] == "LOG-1" and top[0]["distance"] < top[-1]["distance"]
    with db.connect() as conn:
        conn.execute("DROP TABLE kb_test_chunks")


# Fetching (Topic 67): parsing and the no-network fallback, without the network
def test_gdpr_article_parsing_and_placeholders(tmp_path):
    from scripts import fetch_sources

    page = ('<div class="eli-subdivision" id="art_5"><p class="oj-ti-art">Article 5</p>'
            '<div id="art_5.tit_1"><p class="oj-sti-art">Principles</p></div>'
            '<p class="oj-normal">1.&nbsp;&nbsp;Data shall be:</p><table><tr><td><p>(a)</p></td>'
            '<td><p>lawful;</p></td></tr></table><p class="oj-normal">2.&nbsp;The controller.</p></div>'
            '<div class="eli-subdivision" id="art_6"><p>Article 6</p></div>')
    assert fetch_sources.gdpr_article(page, 5) == ("# Article 5: Principles\n\n1. Data shall be:\n(a) lawful;"
                                                   "\n\n2. The controller.\n")
    good = tmp_path / "article-05.md"
    good.write_text("# Article 5: real text\n")
    fetch_sources.placeholder(good, "https://example.invalid", OSError("offline"))
    assert good.read_text() == "# Article 5: real text\n"  # a good copy is never replaced
    missing = tmp_path / "article-06.md"
    fetch_sources.placeholder(missing, "https://example.invalid", OSError("offline"))
    assert missing.read_text().startswith("PLACEHOLDER") and "python -m scripts.fetch_sources" in missing.read_text()
