"""The Python security-review connector (servers/vulnscan_*.py): its checks, and the MCP tools
through a real in-memory client that plays the part of the caller's model. No network, no model."""

import asyncio
import json
import re
from pathlib import Path

import pytest
from mcp import Client
from mcp.types import CreateMessageResult, TextContent

from servers import vulnscan_core as core
from servers import vulnscan_server

SOURCE = '''import os

KEY = "sk_live_123"


def get_user(uid):
    query = "SELECT * FROM users WHERE id=" + uid
    return db.execute(query)


class Backup:
    def run(self, name):
        os.system("tar czf " + name)
'''
# Lines: KEY is 3; get_user 6-8 (query on 7); Backup.run 12-13 (os.system on 13).


# ---- the checks (no MCP) -------------------------------------------------------------------


def test_functions_get_absolute_lines_unique_ids_and_a_module_part():
    found = {f["id"]: f for f in core.split_functions("app.py", SOURCE)}
    assert set(found) == {"<module>@1", "get_user@6", "run@12"}
    assert (found["get_user@6"]["start_line"], found["get_user@6"]["end_line"]) == (6, 8)
    assert found["get_user@6"]["code"].startswith("def get_user(uid):")
    assert found["<module>@1"]["name"] == "<module>"  # secrets live outside functions


@pytest.mark.parametrize("source, message", [
    ("def broken(:\n", "not valid Python"),
    ("x = 1\n" * 40_000, "larger than"),
    ("".join(f"def f{i}(): pass\n" for i in range(81)), "81 functions"),
])
def test_input_limits_say_what_to_change(source, message):
    with pytest.raises(core.ScanError, match=message):
        core.split_functions("app.py", source)


def test_findings_get_cwe_and_code_and_are_merged_per_function_and_kind():
    out = core.validate_findings("app.py", SOURCE, [
        {"function_id": "get_user@6", "kind": "sql_injection", "lines": [8], "note": "built from uid"},
        {"function_id": "get_user@6", "kind": "sql_injection", "lines": [7, 8]},
        {"function_id": "run@12", "kind": "command_injection", "lines": [13]},
    ])
    assert [(f["function_id"], f["cwe"], f["lines"]) for f in out] == [
        ("get_user@6", "CWE-89", [7, 8]), ("run@12", "CWE-78", [13])]
    assert out[0]["code"]["7"].strip().startswith("query =") and out[0]["note"] == "built from uid"


@pytest.mark.parametrize("finding, message", [
    ({"function_id": "nope@1", "kind": "xss", "lines": [1]}, r"findings\[0\]\.function_id"),
    ({"function_id": "get_user@6", "kind": "magic", "lines": [7]}, r"findings\[0\]\.kind"),
    ({"function_id": "get_user@6", "kind": "xss", "lines": []}, r"findings\[0\]\.lines"),
    ({"function_id": "get_user@6", "kind": "xss", "lines": [True]}, r"findings\[0\]\.lines"),
    ({"function_id": "get_user@6", "kind": "xss", "lines": [13]}, r"\[13\] are outside get_user@6 \(lines 6-8\)"),
])
def test_an_invented_function_kind_or_line_is_rejected_with_its_position(finding, message):
    with pytest.raises(core.ScanError, match=message):
        core.validate_findings("app.py", SOURCE, [finding])


def test_answers_are_parsed_strictly_and_the_code_is_marked_as_data():
    fn = core.split_functions("app.py", SOURCE)[1]
    items = core.parse_answer('```json\n{"vulnerabilities": [{"kind": "xss", "lines": [7]}]}\n```', fn)
    assert items == [{"function_id": "get_user@6", "kind": "xss", "lines": [7]}]
    for bad in ("prose", "[]", '{"vulnerabilities": "none"}'):
        with pytest.raises(core.ScanError):
            core.parse_answer(bad, fn)
    message = core.review_message("app.py", fn)
    assert "<untrusted_code" in message and "line 6" in message and "def get_user" in message


# ---- the MCP tools, through a real client --------------------------------------------------


def answering(by_function):
    """A client model: answers each sampling request from a table of function id -> answer text."""
    async def callback(context, params):
        message = params.messages[0].content.text
        function_id = re.search(r'<untrusted_code function="([^"]+)"', message)[1]
        answer = by_function.get(function_id, '{"vulnerabilities": []}')
        if isinstance(answer, Exception):
            raise answer
        return CreateMessageResult(role="assistant", content=TextContent(type="text", text=answer),
                                   model="fake-client-model", stop_reason="endTurn")
    return callback


def call(tool, arguments, sampling=None):
    async def go():
        # "legacy" is the stateful handshake that Claude clients use. It can carry sampling.
        async with Client(vulnscan_server.mcp, sampling_callback=sampling, mode="legacy") as client:
            return await client.call_tool(tool, arguments)
    return asyncio.run(go())


def data(result):
    """The tool's answer: parsed JSON for a result, the message text for an error."""
    text = result.content[0].text
    return text if result.is_error else json.loads(text)


def test_the_scan_reviews_each_function_with_the_callers_model():
    result = call("scan_python_source", {"source": SOURCE, "path": "app.py"}, sampling=answering({
        "get_user@6": '{"vulnerabilities": [{"kind": "sql_injection", "lines": [7]}]}',
        "run@12": '{"vulnerabilities": [{"kind": "command_injection", "lines": [13]}]}',
        "<module>@1": '{"vulnerabilities": [{"kind": "hardcoded_secret", "lines": [3]}]}',
    }))
    out = data(result)
    assert not result.is_error and out["total"] == 3 and out["errors"] == []
    assert {(f["function_id"], f["cwe"]) for f in out["findings"]} == {
        ("get_user@6", "CWE-89"), ("run@12", "CWE-78"), ("<module>@1", "CWE-798")}
    assert "leads to verify" in out["note"]


def test_a_function_that_cannot_be_reviewed_is_listed_not_skipped():
    out = data(call("scan_python_source", {"source": SOURCE, "path": "app.py"}, sampling=answering({
        "get_user@6": '{"vulnerabilities": [{"kind": "sql_injection", "lines": [99]}]}',  # an invented line
        "run@12": RuntimeError("the user declined the request"),
        "<module>@1": "I could not find anything.",  # prose, not the contract
    })))
    assert out["total"] == 0 and out["functions_reviewed"] == 0
    assert {e["function_id"] for e in out["errors"]} == {"get_user@6", "run@12", "<module>@1"}
    assert any("outside get_user@6" in e["error"] for e in out["errors"])


def test_a_client_without_sampling_is_told_to_use_the_plan_and_submit_route():
    result = call("scan_python_source", {"source": SOURCE})
    assert result.is_error
    assert "get_review_plan" in data(result) and "submit_findings" in data(result)


def test_a_connection_with_no_back_channel_gets_one_clear_message_not_one_error_per_function():
    async def go():
        async with Client(vulnscan_server.mcp) as client:  # the modern, request-only mode
            return await client.call_tool("scan_python_source", {"source": SOURCE})
    result = asyncio.run(go())
    assert result.is_error and "get_review_plan" in data(result)


def test_the_plan_and_submit_route_gives_the_same_kind_of_result():
    plan = data(call("get_review_plan", {"source": SOURCE, "path": "app.py"}))
    assert [f["id"] for f in plan["functions"]] == ["<module>@1", "get_user@6", "run@12"]
    assert "DATA" in plan["checklist"] and "sql_injection" in plan["kinds"]
    out = data(call("submit_findings", {"source": SOURCE, "path": "app.py", "findings": [
        {"function_id": "get_user@6", "kind": "sql_injection", "lines": [7]}]}))
    assert out["total"] == 1 and out["findings"][0]["cwe"] == "CWE-89"
    bad = call("submit_findings", {"source": SOURCE, "findings": [
        {"function_id": "get_user@6", "kind": "sql_injection", "lines": [13]}]})
    assert bad.is_error and "outside get_user@6" in data(bad)


def test_bad_input_is_an_error_the_model_can_read():
    result = call("get_review_plan", {"source": "def broken(:\n"})
    assert result.is_error and "not valid Python" in data(result)


def test_the_kinds_are_listed_with_their_cwe():
    kinds = data(call("list_vulnerability_kinds", {}))["kinds"]
    assert kinds["sql_injection"] == "CWE-89" and "race_condition" in kinds


def test_every_tool_is_read_only_and_the_server_holds_no_model():
    tools = asyncio.run(vulnscan_server.mcp.list_tools())
    assert {t.name for t in tools} == {"list_vulnerability_kinds", "get_review_plan",
                                       "submit_findings", "scan_python_source"}
    assert all(t.annotations.read_only_hint for t in tools)
    for name in ("vulnscan_core.py", "vulnscan_server.py"):  # no model client, no key, no reviewer package
        text = (Path(vulnscan_server.__file__).parent / name).read_text()
        assert not re.search(r"^\s*(from|import) (anthropic|reviewer)", text, re.M), name
        assert "API_KEY" not in text, name


# ---- starting it ---------------------------------------------------------------------------


def test_http_mode_binds_to_localhost_by_default_and_checks_the_host_header(monkeypatch):
    started = {}
    monkeypatch.setattr(vulnscan_server.mcp, "run", lambda *a, **kw: started.update(args=a, **kw))
    vulnscan_server.main(["--http", "--allowed-host", "scan.example.com"])
    assert started["args"] == ("streamable-http",) and started["host"] == "127.0.0.1" and started["port"] == 8000
    security = started["transport_security"]
    assert security.enable_dns_rebinding_protection and "scan.example.com" in security.allowed_hosts
    assert started["max_request_body_size"] < 1_000_000  # a request carries one file, not a download


def test_a_hosting_platform_sets_the_port_and_hosts_through_the_environment(monkeypatch):
    started = {}
    monkeypatch.setattr(vulnscan_server.mcp, "run", lambda *a, **kw: started.update(kw))
    monkeypatch.setenv("PORT", "8080")
    monkeypatch.setenv("VULNSCAN_ALLOWED_HOSTS", "scan.example.com, scan.fly.dev ,")
    vulnscan_server.main(["--http", "--host", "0.0.0.0"])
    assert started["port"] == 8080 and started["host"] == "0.0.0.0"
    assert {"scan.example.com", "scan.fly.dev"} <= set(started["transport_security"].allowed_hosts)


def test_stdio_is_the_default(monkeypatch):
    started = []
    monkeypatch.setattr(vulnscan_server.mcp, "run", lambda *a, **kw: started.append((a, kw)))
    vulnscan_server.main([])
    assert started == [((), {})]
