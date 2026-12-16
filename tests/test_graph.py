import pytest

from coding_agent import cli
from coding_agent.agents import get_agent
from coding_agent.tools import TOOLS, run_tool
from coding_agent.tools import graph
from coding_agent.tools.paths import use_workspace

APP = '''\
def helper(x):
    return x + 1


def use_it():
    return helper(2)


class Box:
    def open(self):
        return use_it()
'''


@pytest.fixture(autouse=True)
def workspace(tmp_path):
    (tmp_path / "app.py").write_text(APP)
    (tmp_path / "test_app.py").write_text("from app import use_it\n\n\ndef test_it():\n    assert use_it() == 3\n")
    graph._BUILT.clear()
    with use_workspace(tmp_path):
        yield tmp_path


def ok(tool_, /, **tool_input):
    result = run_tool(tool_, tool_input)
    assert not result.is_error, result.content
    return result.content


def bad(tool_, /, **tool_input):
    result = run_tool(tool_, tool_input)
    assert result.is_error
    return result.content


def test_find_usages_is_gone_and_graph_tools_exist():
    assert "find_usages" not in TOOLS
    assert {"graph_build", "graph_find", "graph_ask"} <= set(TOOLS)


def test_build_makes_the_graph(workspace):
    out = ok("graph_build")
    assert out.startswith("Graph built:") and "nodes" in out
    assert (workspace / "graphify-out" / "graph.json").is_file()


def test_find_builds_the_graph_when_it_is_requested(workspace):
    assert not (workspace / "graphify-out").exists()
    out = ok("graph_find", kind="callers", name="helper")
    assert "(The graph was rebuilt first.)" in out and "app.py:6" in out and "use_it" in out
    # a second request finds the graph fresh and does not build again
    assert "rebuilt" not in ok("graph_find", kind="callers", name="helper")


def test_graph_is_rebuilt_after_a_file_changes_and_after_a_delete(workspace):
    ok("graph_find", kind="definition", name="helper")
    (workspace / "app.py").write_text(APP + "\n\ndef newer():\n    return helper(9)\n")
    out = ok("graph_find", kind="callers", name="helper")
    assert "rebuilt" in out and "newer" in out
    (workspace / "app.py").write_text("def only_this():\n    return 1\n")
    out = ok("graph_find", kind="definition", name="only_this")
    assert "rebuilt" in out and "app.py:1" in out
    assert "No symbol" in ok("graph_find", kind="definition", name="helper") or "not found" in ok("graph_find", kind="definition", name="helper")


def test_each_kind(workspace):
    assert "app.py:1" in ok("graph_find", kind="definition", name="helper")
    assert "use_it" in ok("graph_find", kind="callees", name="Box.open")
    assert "helper" in ok("graph_find", kind="outline", name="app.py")
    assert "test_app.py" in ok("graph_find", kind="importers", name="app.py")
    assert "use_it" in ok("graph_find", kind="affected", name="helper", depth=2)
    assert "test_app.py" in ok("graph_find", kind="tests", name="use_it")


def test_ask_modes(workspace):
    assert "helper" in ok("graph_ask", mode="explain", text="helper")
    assert "helper" in ok("graph_ask", mode="path", text="Box", target="helper")
    assert "NODE" in ok("graph_ask", mode="query", text="what calls helper", budget=800)


def test_unknown_name_is_an_answer_not_an_error():
    assert "no symbol" in ok("graph_find", kind="definition", name="zzz_missing").lower() or "not found" in ok("graph_find", kind="definition", name="zzz_missing")


def test_bad_input_is_refused(workspace):
    bad("graph_find", kind="nonsense", name="x")
    bad("graph_find", kind="definition", name="--help")
    bad("graph_find", kind="definition", name="a\nb")
    bad("graph_find", kind="definition", name="")
    bad("graph_find", kind="callers", name="helper", depth=0)
    bad("graph_find", kind="outline", name="../outside.py")
    bad("graph_find", kind="outline", name=".env")
    bad("graph_ask", mode="path", text="a")  # no target
    bad("graph_ask", mode="query", text="x", budget=5)
    bad("graph_ask", mode="other", text="x")


def test_agents_cannot_write_into_the_graph_folder(workspace):
    ok("graph_build")
    assert "graphify-out" in bad("write_file", path="graphify-out/graph.json", content="{}", overwrite=True)


def test_workspace_file_named_like_a_module_is_not_run(workspace):
    (workspace / "graphify.py").write_text("raise SystemExit('hijacked')\n")
    (workspace / "networkx.py").write_text("raise SystemExit('hijacked')\n")
    assert ok("graph_build").startswith("Graph built")


def test_api_keys_do_not_reach_graphify(workspace, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    seen = {}
    real = graph.subprocess.run

    def spy(cmd, **kw):
        seen.update(kw["env"])
        return real(cmd, **kw)

    monkeypatch.setattr(graph.subprocess, "run", spy)
    ok("graph_build")
    assert "ANTHROPIC_API_KEY" not in seen and "PATH" in seen


def test_graph_files_are_not_checked_as_project_code(workspace):
    ok("graph_build")
    assert "No syntax problems" in ok("check_syntax")
    assert "graphify-out" not in ok("check_constraints")


def test_every_agent_has_the_graph_tools():
    from coding_agent.agents import PROMPT_FILES

    for name in PROMPT_FILES:
        spec = get_agent(name)
        assert {"graph_find", "graph_ask", "graph_build"} <= set(spec.tool_names), name
        assert "find_usages" not in spec.tool_names
        assert "graph_find" in spec.system_prompt, name
        assert {"graph_find", "graph_ask", "graph_build"} <= {d["name"] for d in spec.definitions()}
    assert get_agent("coder").system_prompt.count("graph_find") >= 2
    assert "## Knowledge graph" in get_agent("backend").system_prompt


def test_cli_build_graph(workspace, capsys):
    assert cli.main(["--build-graph", "--workspace", str(workspace)]) == 0
    assert "Graph built" in capsys.readouterr().out
    assert cli.main(["--build-graph", "--workspace", str(workspace / "nope")]) == 2
    with pytest.raises(SystemExit):
        cli.main(["--workspace", str(workspace)])  # no agent and no --build-graph


# ---- live watcher ----

import time


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("CODING_AGENT_GRAPH_WATCH", "1")
    monkeypatch.setattr(graph, "WATCH_DEBOUNCE_SECONDS", 0.5)
    yield
    graph.stop_all_watchers()


def test_watcher_starts_after_the_first_build_and_stops(workspace, live):
    root = workspace.resolve()
    assert not graph.watcher_running(root)
    ok("graph_find", kind="definition", name="helper")
    assert graph.watcher_running(root)
    pid = graph._WATCHERS[root].pid
    graph.stop_watcher(root)
    assert not graph.watcher_running(root)
    with pytest.raises(ProcessLookupError):
        import os
        os.kill(pid, 0)


def test_watcher_keeps_the_graph_current_without_a_new_build(workspace, live):
    root = workspace.resolve()
    ok("graph_find", kind="definition", name="helper")
    builds = []
    real = graph.build_graph
    graph.build_graph = lambda r: builds.append(r) or real(r)
    try:
        (workspace / "app.py").write_text(APP + "\n\ndef newer():\n    return helper(9)\n")
        out = ok("graph_find", kind="callers", name="helper")
    finally:
        graph.build_graph = real
    assert "newer" in out and "rebuilt" not in out
    assert builds == []  # the watcher did the work


def test_a_delete_still_gives_a_current_graph(workspace, live, monkeypatch):
    monkeypatch.setattr(graph, "WATCH_WAIT_SECONDS", 3.0)
    ok("graph_find", kind="definition", name="helper")
    (workspace / "app.py").write_text("def only_this():\n    return 1\n")
    assert "app.py:1" in ok("graph_find", kind="definition", name="only_this")
    assert "helper" not in ok("graph_find", kind="outline", name="app.py")


def test_run_agent_stops_its_watcher(workspace, live):
    from coding_agent import loop
    from test_loop import call, make_client, reply, text

    client = make_client(reply([call("a", "graph_find", kind="definition", name="helper")], "tool_use"), reply([text("done")]))
    result = loop.run_agent(get_agent("qa"), "x", workspace, client=client)
    assert result.status == "done"
    assert not graph._WATCHERS or not any(graph.watcher_running(r) for r in graph._WATCHERS)


def test_no_watcher_when_turned_off(workspace, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_GRAPH_WATCH", "0")
    ok("graph_find", kind="definition", name="helper")
    assert not graph._WATCHERS


def test_cli_watch_graph_stops_on_ctrl_c(workspace, live, monkeypatch, capsys):
    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", lambda s: interrupt(s) if s == 1 else None)
    assert cli.main(["--watch-graph", "--workspace", str(workspace)]) == 0
    assert "Watching" in capsys.readouterr().out
    assert not any(graph.watcher_running(r) for r in graph._WATCHERS)
