from types import SimpleNamespace as NS

from coding_agent.pipeline import save_prd


def test_written_md_files_are_the_prd(tmp_path):
    work, prds = tmp_path / "work", tmp_path / "prds"
    (work / "docs").mkdir(parents=True)
    prds.mkdir()
    (work / "docs" / "part1.md").write_text("# Part 1\n")
    (work / "docs" / "part2.md").write_text("# Part 2\n")
    (work / "notes.txt").write_text("x")
    result = NS(files_written=["docs/part1.md", "docs/part2.md", "notes.txt"], final_text="Summary only.")
    save_prd("product_architect", result, work, prds)
    saved = sorted(p.name for p in prds.rglob("*.md"))
    assert saved == ["part1.md", "part2.md"]  # the summary is not saved as a PRD


def test_final_message_is_the_prd_when_no_file_was_written(tmp_path):
    prds = tmp_path / "prds"
    prds.mkdir()
    save_prd("backend", NS(files_written=[], final_text="# Backend PRD"), tmp_path, prds)
    assert (prds / "02_backend_prd.md").read_text() == "# Backend PRD\n"


def test_a_prd_in_a_subfolder_reaches_the_next_agent(tmp_path, monkeypatch):
    from coding_agent import pipeline

    seen = {}

    def fake_run_agent(spec, message, workspace, **kw):
        seen[spec.name] = message
        (workspace).mkdir(parents=True, exist_ok=True)
        if spec.name == "product_architect":
            (workspace / "prd.md").write_text("# THE PRODUCT PRD\n")
            return NS(status="done", final_text="Summary.", files_written=["prd.md"])
        return NS(status="done", final_text="# done", files_written=[])

    monkeypatch.setattr(pipeline.loop, "run_agent", fake_run_agent)
    events = []
    status = pipeline.run_pipeline("a to-do app", tmp_path, client=None, model="m", compat=True, include_coder=False,
                                   emit=events.append, cancel=__import__("threading").Event())
    assert status == "done"
    assert "THE PRODUCT PRD" in seen["backend"] and "THE PRODUCT PRD" in seen["orchestrator"]
    assert "Do not ask questions" in seen["backend"]
