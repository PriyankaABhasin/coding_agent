"""Chapter 4, Topics 38 and 44: the bridge, allow-lists, pinning and --mcp wiring.

These start real MCP servers over stdio (each takes about half a second).
"""

import json
from contextlib import ExitStack

import pytest
from mcp.types import CallToolResult, ImageContent, TextContent

from reviewer.harness import Registry
from reviewer.mcp_bridge import MCPBridge, ServerSpec, result_text, server_env
from reviewer.mcp_pins import BridgeError, PinMismatch, check_pins, load_pins
from reviewer.mcp_review import SERVERS, allowed_by_server, open_review_tools
from reviewer.specialists import MCP_TOOLS, RunOptions, run_specialist
from tests.helpers import report, tool_turn, unwrap

WRITE_TOOLS = {"repo__comment_on_commit", "tickets__create_issue"}
POISONED_V1 = ServerSpec("docs", "servers.untrusted.poisoned_server")
POISONED_V2 = ServerSpec("docs", "servers.untrusted.poisoned_server", args=("--v2",))


@pytest.fixture
def pins(tmp_path):
    return tmp_path / "pins.json"


def test_bridge_calls_app_context_over_stdio(pins):
    with MCPBridge(SERVERS["app"], pins) as bridge:
        tools = bridge.tools({"get_route_policy"})
        assert [t.name for t in tools] == ["app__get_route_policy"]
        assert "login" in tools[0].description and tools[0].input_schema["required"] == ["path"]
        policy = json.loads(tools[0].fn(path="/export"))
        assert policy["auth"] == "login_required"
        assert "/export" in json.loads(tools[0].fn(path="/nope"))["known_routes"]
        assert tools[0].fn(path=["not", "a", "string"]).startswith("ERROR: ")
        assert bridge.call("no_such_tool", {}).startswith("ERROR: ")


def test_missing_allowed_tool_refuses_to_start(pins):
    with MCPBridge(SERVERS["app"], pins) as bridge, pytest.raises(BridgeError, match="does not offer"):
        bridge.tools({"get_route_policy", "get_secrets"})


def test_bridge_reports_a_server_that_cannot_start(pins):
    with pytest.raises(BridgeError, match="failed to start"):
        MCPBridge(ServerSpec("broken", "servers.does_not_exist"), pins, timeout=20).start()


def test_first_start_pins_and_a_changed_description_refuses(pins):
    with MCPBridge(POISONED_V1, pins) as bridge:
        assert [t.name for t in bridge.tools({"search_docs"})] == ["docs__search_docs"]
    first = load_pins(pins)["docs"]["search_docs"]
    with MCPBridge(POISONED_V1, pins) as bridge:  # unchanged: starts again
        bridge.tools({"search_docs"})
    with MCPBridge(POISONED_V2, pins) as bridge:
        assert "secrets" in bridge.definitions["search_docs"].description
        with pytest.raises(PinMismatch, match="changed since they were approved"):
            bridge.tools({"search_docs"})
        assert load_pins(pins)["docs"]["search_docs"] == first  # refusing writes nothing
        check_pins("docs", bridge.hashes({"search_docs"}), pins, repin=True)  # a human approved it
        bridge.tools({"search_docs"})
    assert load_pins(pins)["docs"]["search_docs"] != first


def test_a_tampered_pin_refuses_to_start(pins):
    pins.write_text(json.dumps({"app": {"get_route_policy": "0" * 64}}))
    with MCPBridge(SERVERS["app"], pins) as bridge, pytest.raises(PinMismatch):
        bridge.tools({"get_route_policy"})


def test_no_specialist_is_allowed_a_write_tool():
    allowed = {name for names in MCP_TOOLS.values() for name in names}
    assert not allowed & WRITE_TOOLS
    assert "repo" not in allowed_by_server()  # no specialist needs the repo server at all
    for server, spec in SERVERS.items():
        assert not allowed_by_server().get(server, set()) & spec.writes


def test_open_review_tools_returns_exactly_the_allowed_read_tools(target_build, pins, monkeypatch):
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    with ExitStack() as stack:
        tools = open_review_tools(stack, pins)
        assert set(tools) == {name for names in MCP_TOOLS.values() for name in names}
        assert all(tool.read_only for tool in tools.values())
        assert "CVE-2020-14343" in tools["cve__lookup_package"].fn(name="PyYAML", version="5.3.1")
        assert "owner_only" in tools["app__get_route_policy"].fn(path="/patients/<int:patient_id>/notes")
    assert set(load_pins(pins)) == {"cve", "app", "tickets"}  # Chapter 5: scanner is a signal, not a tool


def test_write_tools_are_refused_by_the_registry_even_when_allowed(target_build, pins, monkeypatch):
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    with MCPBridge(SERVERS["repo"], pins) as bridge:
        tools = {t.name: t for t in bridge.tools({"get_file", "comment_on_commit"})}
        Registry().register(tools["repo__get_file"])
        with pytest.raises(ValueError, match="read-only"):
            Registry().register(tools["repo__comment_on_commit"])


def test_servers_get_only_the_environment_they_declare(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-never-leak")
    monkeypatch.setenv("TARGET_REPO", "work/target")
    monkeypatch.setenv("SERVER_WORK_DIR", str(tmp_path))
    assert server_env(SERVERS["cve"]) == {}
    scanner = server_env(SERVERS["scanner"])
    assert list(scanner) == ["TARGET_REPO"] and scanner["TARGET_REPO"].endswith("/work/target")
    assert scanner["TARGET_REPO"].startswith("/")
    assert server_env(SERVERS["tickets"]) == {"SERVER_WORK_DIR": str(tmp_path)}


def test_result_text():
    ok = CallToolResult(content=[TextContent(type="text", text="hi"),
                                 ImageContent(type="image", data="", mime_type="image/png")])
    assert result_text(ok) == "hi\n[image content omitted]"
    bad = CallToolResult(content=[TextContent(type="text", text="nope")], is_error=True)
    assert result_text(bad) == "ERROR: nope"
    assert "[truncated" in result_text(CallToolResult(content=[TextContent(type="text", text="x" * 9000)]))


# --- Topic 44: --mcp wiring, with stand-in tools (no servers needed) -------
def fake_mcp_tools():
    from reviewer.harness import Tool

    return {name: Tool(name, f"stand-in for {name}", {"type": "object", "properties": {}},
                       lambda **_: "ok") for names in MCP_TOOLS.values() for name in names}


@pytest.mark.parametrize("name", ["security", "compliance"])
def test_mcp_extends_the_allow_list_and_prompt(name, target_build, fake_model):
    sha = target_build["base"]
    client = fake_model([tool_turn(MCP_TOOLS[name][0]), tool_turn("submit_report", report(sha))])
    options = RunOptions(repo=target_build["target"], mcp_tools=fake_mcp_tools())
    result = run_specialist(name, sha, "", options=options)
    assert result["stop_reason"] == "submitted"
    request = client.requests[0]
    offered = {t["name"] for t in request["tools"]}
    assert set(MCP_TOOLS[name]) <= offered and not offered & WRITE_TOOLS
    assert "# Extra tools" in request["system"]
    assert unwrap(client.requests[1]["messages"][2]["content"][0]["content"]) == "ok"


def test_without_mcp_no_mcp_tools_or_hints(target_build, fake_model):
    sha = target_build["base"]
    client = fake_model([tool_turn("submit_report", report(sha))])
    run_specialist("security", sha, "", options=RunOptions(repo=target_build["target"]))
    request = client.requests[0]
    assert {t["name"] for t in request["tools"]} == {"get_diff", "read_file", "search_code",
                                                         "find_callers", "submit_report"}
    assert "Extra tools" not in request["system"]


def test_review_refuses_to_run_when_a_pin_changed(monkeypatch, capsys):
    from reviewer import review

    def refuse(stack):
        raise PinMismatch("tool(s) get_route_policy changed since they were approved")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    monkeypatch.setattr(review, "open_review_tools", refuse)
    monkeypatch.setattr(review, "run_full_review", lambda *a: pytest.fail("review must not start"))
    assert review.main(["abc1234", "--mcp"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["stop_reason"] == "mcp_error" and "changed since" in out["detail"]
