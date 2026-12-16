import pytest

import llm
from llm import LLMError, OpenRouterLLM, make_llm


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def reply(text="hi", finish="stop"):
    return {"choices": [{"message": {"content": text}, "finish_reason": finish}]}


def test_request_shape_and_reply():
    seen = {}

    def post(url, headers, body):
        seen.update(url=url, headers=headers, body=body)
        return reply('{"a": 1}')

    out = OpenRouterLLM("z-ai/glm-5.3", post=post).complete("SYS", [{"role": "user", "content": "q"}])
    assert out == '{"a": 1}' and seen["url"].endswith("/chat/completions")
    assert seen["headers"]["Authorization"] == "Bearer k"
    assert seen["body"]["model"] == "z-ai/glm-5.3"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "SYS"}


def test_missing_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        OpenRouterLLM("m")


def test_retries_transient_then_succeeds_but_not_auth_errors():
    calls = []

    def flaky(url, headers, body):
        calls.append(1)
        if len(calls) < 3:
            raise LLMError("HTTP 429: slow down")
        return reply()

    assert OpenRouterLLM("m", post=flaky).complete("s", []) == "hi" and len(calls) == 3

    def unauthorized(url, headers, body):
        calls.append(1)
        raise LLMError("HTTP 401: bad key")

    calls.clear()
    with pytest.raises(LLMError, match="401"):
        OpenRouterLLM("m", post=unauthorized).complete("s", [])
    assert len(calls) == 1


@pytest.mark.parametrize("data,msg", [
    ({"error": {"message": "boom"}}, "boom"),
    ({"choices": []}, "unexpected"),
    (reply("", "stop"), "empty"),
    (reply("partial", "length"), "cut off"),
])
def test_bad_replies(data, msg):
    with pytest.raises(LLMError, match=msg):
        OpenRouterLLM("m", post=lambda *a: data).complete("s", [])


def test_make_llm_routes_by_slug():
    assert isinstance(make_llm("deepseek/deepseek-v4-pro"), OpenRouterLLM)
    assert make_llm("z-ai/glm-5.3").model == "z-ai/glm-5.3"


def test_stream_assembly_ignores_keepalives_and_joins_text():
    lines = [b": OPENROUTER PROCESSING", b"", b'data: {"choices":[{"delta":{"content":"he"}}]}',
             b'data: {"choices":[{"delta":{"content":"llo"},"finish_reason":"stop"}]}', b"data: [DONE]"]
    out = llm.assemble_stream(lines)
    assert out["choices"][0]["message"]["content"] == "hello" and out["choices"][0]["finish_reason"] == "stop"


def test_stream_error_chunk_and_length():
    assert "error" in llm.assemble_stream([b'data: {"error": {"message": "x"}}'])
    out = llm.assemble_stream([b'data: {"choices":[{"delta":{"content":"a"},"finish_reason":"length"}]}'])
    assert out["choices"][0]["finish_reason"] == "length"


def test_connection_reset_is_a_retryable_network_error(monkeypatch):
    def boom(*a, **k):
        raise ConnectionResetError("reset")
    monkeypatch.setattr(llm.urllib.request, "urlopen", boom)
    with pytest.raises(LLMError, match="network error"):
        llm._post("http://x", {}, {})
