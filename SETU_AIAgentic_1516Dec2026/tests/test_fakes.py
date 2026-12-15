"""Chapter 0 (course setup): prove FakeClient behaves like the SDK parts we use."""

import json

import pytest

from tests.fakes import FakeClient, FakeMessage, TextBlock, Usage


def test_text_reply_shape():
    client = FakeClient(["hello"])
    msg = client.messages.create(model="m", max_tokens=10, messages=[])
    assert msg.stop_reason == "end_turn"
    assert [b.type for b in msg.content] == ["text"]
    assert msg.content[0].text == "hello"
    assert msg.usage.input_tokens == 10 and msg.usage.output_tokens == 5


def test_tool_use_reply_with_text_and_usage():
    client = FakeClient([{
        "text": "Let me look.",
        "tool_uses": [
            {"name": "read_file", "input": {"path": "app.py"}, "id": "t1"},
            {"name": "grep", "input": {"pattern": "eval("}},
        ],
        "input_tokens": 120,
        "output_tokens": 30,
    }])
    msg = client.messages.create(model="m", max_tokens=10, messages=[])
    assert msg.stop_reason == "tool_use"
    text, first, second = msg.content
    assert text.type == "text" and text.text == "Let me look."
    assert (first.type, first.name, first.input, first.id) == (
        "tool_use", "read_file", {"path": "app.py"}, "t1")
    assert second.name == "grep" and second.id.startswith("toolu_fake_")
    assert (msg.usage.input_tokens, msg.usage.output_tokens) == (120, 30)


def test_responses_come_in_script_order_and_then_run_out():
    client = FakeClient(["one", "two"])
    assert client.messages.create(messages=[]).content[0].text == "one"
    assert client.messages.create(messages=[]).content[0].text == "two"
    with pytest.raises(AssertionError, match="exhausted"):
        client.messages.create(messages=[])


def test_prebuilt_message_and_stop_reason_override():
    prebuilt = FakeMessage(content=[TextBlock("x")], stop_reason="max_tokens",
                           usage=Usage(1, 2))
    client = FakeClient([prebuilt, {"text": "cut", "stop_reason": "max_tokens"}])
    assert client.messages.create(messages=[]) is prebuilt
    assert client.messages.create(messages=[]).stop_reason == "max_tokens"


def test_requests_are_recorded_as_snapshots():
    client = FakeClient(["a", "b"])
    messages = [{"role": "user", "content": "review this"}]
    client.messages.create(model="m", system="be careful", messages=messages)
    # The agent mutates its message list between calls; the log must not change.
    messages.append({"role": "assistant", "content": "ok"})
    client.messages.create(model="m", messages=messages)

    first, second = client.requests
    assert first["system"] == "be careful"
    assert len(first["messages"]) == 1
    assert len(second["messages"]) == 2


def test_count_tokens_default_is_json_length_over_four():
    client = FakeClient()
    messages = [{"role": "user", "content": "x" * 100}]
    result = client.messages.count_tokens(model="m", messages=messages)
    assert result.input_tokens == len(json.dumps(messages)) // 4
    assert client.count_requests[0]["messages"] == messages


def test_count_tokens_handles_fake_blocks_in_history():
    client = FakeClient([{"tool_uses": [{"name": "t", "input": {}}]}])
    reply = client.messages.create(messages=[])
    history = [{"role": "assistant", "content": reply.content}]
    assert client.messages.count_tokens(messages=history).input_tokens > 0


def test_count_tokens_overrides():
    assert FakeClient(token_count=999).messages.count_tokens(
        messages=[]).input_tokens == 999
    by_len = FakeClient(token_count=lambda req: 10 * len(req["messages"]))
    assert by_len.messages.count_tokens(messages=[1, 2, 3]).input_tokens == 30
