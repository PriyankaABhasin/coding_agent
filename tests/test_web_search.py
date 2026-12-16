"""Tests for web_search with a fake client. No network and no cost."""

import os
from types import SimpleNamespace as NS

import pytest

from coding_agent.tools import TOOL_DEFINITIONS, run_tool
from coding_agent.tools.web_search import web_search


def make_response(content, stop_reason="end_turn"):
    return NS(content=content, stop_reason=stop_reason, stop_details=None)


SEARCH_BLOCKS = [
    NS(type="text", text="I will search.", citations=None),
    NS(type="server_tool_use", name="web_search", input={"query": "acme api rate limit"}),
    NS(
        type="web_search_tool_result",
        content=[
            NS(url="https://docs.acme.com/limits", title="Limits", page_age="March 3, 2026"),
            NS(url="https://blog.example.com/x", title="Blog", page_age=None),
        ],
    ),
    NS(
        type="text",
        text="The limit is 100 requests per minute.",
        citations=[NS(url="https://docs.acme.com/limits", title="Limits")],
    ),
]


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def test_formats_answer_sources_and_queries():
    client = FakeClient(make_response(SEARCH_BLOCKS))
    text = web_search("acme api rate limit", client=client)
    assert "The limit is 100 requests per minute." in text
    assert "I will search." not in text  # text before the search results is dropped
    assert "1. Limits - https://docs.acme.com/limits (page date: March 3, 2026) [cited]" in text
    assert "2. Blog - https://blog.example.com/x" in text and "[cited]" not in text.split("2. Blog")[1]
    assert "- acme api rate limit" in text


def test_request_uses_haiku_and_web_search_tool():
    client = FakeClient(make_response(SEARCH_BLOCKS))
    web_search("q", allowed_domains=["docs.acme.com"], max_searches=2, client=client)
    call = client.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    tool = call["tools"][0]
    assert tool == {
        "type": "web_search_20260318",
        "name": "web_search",
        "max_uses": 2,
        "allowed_domains": ["docs.acme.com"],
    }


def test_model_can_be_set_by_environment(monkeypatch):
    monkeypatch.setenv("CODING_AGENT_SEARCH_MODEL", "claude-sonnet-5-5")
    client = FakeClient(make_response(SEARCH_BLOCKS))
    web_search("q", client=client)
    assert client.calls[0]["model"] == "claude-sonnet-5-5"


def test_pause_turn_is_continued():
    paused = make_response(SEARCH_BLOCKS[:3], stop_reason="pause_turn")
    final = make_response([NS(type="text", text="Done answer.", citations=None)])
    client = FakeClient(paused, final)
    text = web_search("q", client=client)
    assert len(client.calls) == 2
    assert client.calls[1]["messages"][-1]["role"] == "assistant"
    assert "Done answer." in text and "docs.acme.com/limits" in text


def test_search_error_object_is_reported():
    blocks = [
        NS(type="web_search_tool_result", content=NS(error_code="max_uses_exceeded")),
        NS(type="text", text="", citations=None),
    ]
    text = web_search("q", client=FakeClient(make_response(blocks)))
    assert "Not found" in text and "max_uses_exceeded" in text


def test_refusal_and_bad_input_are_errors():
    refused = NS(content=[], stop_reason="refusal", stop_details=NS(category="cyber"))
    assert "declined" in run_tool_with(FakeClient(refused))
    with pytest.raises(Exception):
        web_search("", client=FakeClient())
    with pytest.raises(Exception):
        web_search("q", max_searches=9, client=FakeClient())


def run_tool_with(client):
    try:
        web_search("q", client=client)
    except Exception as error:
        return str(error)
    return ""


def test_run_tool_reports_errors_without_raising():
    result = run_tool("web_search", {"query": ""})
    assert result.is_error


def test_definitions_are_valid_and_match_registry():
    from coding_agent.tools import TOOLS

    assert [t["name"] for t in TOOL_DEFINITIONS] == list(TOOLS)
    for tool in TOOL_DEFINITIONS:
        assert tool["description"] and tool["input_schema"]["type"] == "object"
        assert set(tool["input_schema"]["required"]) <= set(tool["input_schema"]["properties"])


@pytest.mark.skipif(os.environ.get("RUN_LIVE") != "1", reason="live API call. Set RUN_LIVE=1.")
def test_live_search():
    text = web_search("What is the current latest stable Python release version?", max_searches=1)
    assert "SOURCES" in text and "http" in text
