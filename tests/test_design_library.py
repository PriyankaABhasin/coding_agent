import pytest

from coding_agent import design_library as dl
from coding_agent import loop
from coding_agent.agents import get_agent
from coding_agent.tools.paths import ToolError

from test_loop import call, make_client, reply, text

pytestmark = pytest.mark.skipif(not dl.LIBRARY_DIR.is_dir(), reason="awesome-design-md submodule not initialised")


def test_library_has_entries_and_catalog():
    library = dl.load_library()
    names = library.names()
    assert len(names) > 100 and "airbnb" in names and "linear.app" in names
    catalog = library.catalog()
    assert "- airbnb - " in catalog and catalog.count("\n") + 1 == len(names)
    assert all(len(line) < 160 for line in catalog.splitlines())


def test_frontend_agent_always_has_the_library():
    spec = get_agent("frontend")
    assert spec.system_prompt.startswith("# Frontend Agent")
    assert "## Required reference library: DESIGN.md files" in spec.system_prompt
    assert "- airbnb - " in spec.system_prompt
    assert dl.TOOL_NAME in {d["name"] for d in spec.definitions()}
    assert spec.required_tools == (dl.TOOL_NAME,)


def test_other_agents_do_not_get_the_library():
    for name in ("backend", "coder", "orchestrator", "qa", "data_modelling"):
        spec = get_agent(name)
        assert "## Required reference library" not in spec.system_prompt and not spec.required_tools
        assert dl.TOOL_NAME not in spec.tool_names + tuple(spec.extra_tools)


def test_read_serves_only_catalog_names():
    library = dl.load_library()
    assert "colors:" in library.read("airbnb")
    for bad in ("../README", "airbnb/../airbnb", "", "AIRBNB", None, "/etc/passwd"):
        with pytest.raises(ToolError):
            library.read(bad)
    with pytest.raises(ToolError, match="Did you mean: .*linear.app"):
        library.read("linear")


def test_every_run_sends_library_and_tool_to_the_api(tmp_path):
    client = make_client(reply([call("a", dl.TOOL_NAME, name="airbnb")], "tool_use"), reply([text("done")]))
    result = loop.run_agent(get_agent("frontend"), "write the PRD", tmp_path, client=client)
    request = client.requests[0]
    assert "Required reference library" in request["system"]
    assert dl.TOOL_NAME in {t["name"] for t in request["tools"]}
    assert result.status == "done"
    assert "colors:" in client.requests[1]["messages"][-1]["content"][0]["content"]


def test_agent_cannot_finish_without_using_the_library(tmp_path):
    # first final message is refused. The model then loads a file and finishes.
    client = make_client(
        reply([text("PRD without references")]),
        reply([call("a", dl.TOOL_NAME, name="linear.app")], "tool_use"),
        reply([text("PRD with references")]),
    )
    result = loop.run_agent(get_agent("frontend"), "x", tmp_path, client=client)
    assert result.status == "done" and result.final_text == "PRD with references"
    assert "required tool" in client.requests[1]["messages"][-1]["content"]


def test_run_fails_if_the_model_keeps_ignoring_the_library(tmp_path):
    client = make_client(*[reply([text("no")]) for _ in range(5)])
    result = loop.run_agent(get_agent("frontend"), "x", tmp_path, client=client)
    assert result.status == "failed" and dl.TOOL_NAME in result.error


def test_a_failed_call_does_not_count_as_use(tmp_path):
    client = make_client(
        reply([call("a", dl.TOOL_NAME, name="not-a-design")], "tool_use"),
        reply([text("done")]), reply([text("done")]), reply([text("done")]),
    )
    result = loop.run_agent(get_agent("frontend"), "x", tmp_path, client=client)
    assert result.status == "failed"


def test_missing_library_stops_the_agent(tmp_path, monkeypatch, capsys):
    with pytest.raises(dl.DesignLibraryError, match="git submodule update"):
        dl.load_library(tmp_path / "nowhere")
    monkeypatch.setattr(dl, "LIBRARY_DIR", tmp_path / "gone")
    with pytest.raises(dl.DesignLibraryError):
        get_agent("frontend")
    from coding_agent import cli

    assert cli.main(["--agent", "frontend", "--workspace", str(tmp_path), "--task", "x"]) == 2
    assert "not installed" in capsys.readouterr().err
