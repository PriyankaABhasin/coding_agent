"""Chapter 0 (course setup): reviewer.llm picks models from env and honours the test hook."""

import json

import pytest

from reviewer import llm
from tests.fakes import FakeClient


@pytest.fixture(autouse=True)
def _clean_override():
    yield
    llm.reset_client()


def test_set_and_reset_client(monkeypatch):
    fake = FakeClient(["hi"])
    llm.set_client(fake)
    assert llm.get_client() is fake
    assert llm.get_client(max_retries=0) is fake

    llm.reset_client()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert llm.get_client() is not fake


def test_get_client_passes_max_retries(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert llm.get_client(max_retries=0).max_retries == 0


@pytest.mark.parametrize("role,var", sorted(llm.ROLE_ENV_VARS.items()))
def test_model_reads_role_variable(monkeypatch, role, var):
    monkeypatch.setenv(var, "model-from-env")
    assert llm.model(role) == "model-from-env"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_model_missing_variable_names_it(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("PLANNER_MODEL", raising=False)
    else:
        monkeypatch.setenv("PLANNER_MODEL", value)
    with pytest.raises(RuntimeError, match="PLANNER_MODEL"):
        llm.model("planner")


def test_model_unknown_role():
    with pytest.raises(ValueError, match="review"):
        llm.model("summariser")


def test_require_api_key_exits_cleanly(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        llm.require_api_key()


def test_openrouter_client_uses_bearer_key_and_never_the_anthropic_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key-not-real")
    client = llm.get_client(max_retries=0)
    assert str(client.base_url).startswith(llm.OPENROUTER_BASE_URL)
    assert client.auth_headers == {"Authorization": "Bearer or-key-not-real"}
    assert client.max_retries == 0


def test_openrouter_needs_its_own_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key-not-real")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENROUTER_API_KEY"):
        llm.require_api_key()


def test_openrouter_token_count_is_estimated_locally(monkeypatch):
    # OpenRouter has no count_tokens endpoint: the client must never be asked.
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    request = {"model": "m", "messages": [{"role": "user", "content": "x" * 3000}]}
    assert llm.count_tokens(None, **request).input_tokens > 1000


def test_unknown_provider_is_named(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValueError, match="openrouter"):
        llm.provider()


def _completion(text="pong", **extra):
    body = {
        "model": "vendor/model",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
    }
    body.update(extra)
    return body


def test_parse_chat_response_reads_text_and_usage():
    result = llm.parse_chat_response(_completion("pong"))
    assert result.text == "pong"
    assert result.finish_reason == "stop"
    assert (result.input_tokens, result.output_tokens) == (3, 1)


def test_parse_chat_response_joins_text_parts_and_keeps_tool_calls():
    payload = _completion(None)
    payload["choices"][0]["message"] = {
        "content": [{"type": "text", "text": "hi "}, {"type": "text", "text": "there"}],
        "tool_calls": [{"id": "call_1", "function": {"name": "lookup", "arguments": "{}"}}],
    }
    result = llm.parse_chat_response(payload)
    assert result.text == "hi there"
    assert result.tool_calls[0]["function"]["name"] == "lookup"


@pytest.mark.parametrize("payload", [None, [], {"choices": []}, {"error": {"message": "overloaded"}}])
def test_parse_chat_response_rejects_a_bad_payload(payload):
    with pytest.raises(llm.LLMError):
        llm.parse_chat_response(payload)


def test_chat_needs_an_openrouter_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model", send=lambda *a: None)


def test_chat_parses_a_successful_response(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")
    monkeypatch.setenv("REDACT", "0")
    seen = {}

    def send(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=body, timeout=timeout)
        return 200, json.dumps(_completion("pong"))

    result = llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                      timeout=12, send=send, sleep=lambda _s: None)
    assert result.text == "pong"
    assert seen["url"] == llm.OPENROUTER_CHAT_URL
    assert seen["headers"]["Authorization"] == "Bearer or-key-not-real"
    assert seen["body"]["messages"][0]["content"] == "ping"
    assert seen["timeout"] == 12
    assert "or-key-not-real" not in json.dumps(seen["body"])


def test_chat_retries_timeouts_with_exponential_backoff(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")
    waits = []
    calls = {"n": 0}

    def send(url, headers, body, timeout):
        calls["n"] += 1
        if calls["n"] < 3:
            raise llm.LLMTimeout("OpenRouter timed out after 5s")
        return 200, json.dumps(_completion("pong"))

    result = llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                      timeout=5, send=send, sleep=waits.append)
    assert result.text == "pong"
    assert calls["n"] == 3
    assert waits == [1.0, 2.0]


def test_chat_raises_timeout_when_every_attempt_stalls(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")

    def send(url, headers, body, timeout):
        raise llm.LLMTimeout("OpenRouter timed out after 5s")

    with pytest.raises(llm.LLMTimeout):
        llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                 max_attempts=3, send=send, sleep=lambda _s: None)


def test_chat_retries_429_and_not_401(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")
    waits = []
    calls = {"n": 0}

    def send(url, headers, body, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            return 429, "slow down"
        return 200, json.dumps(_completion("ok"))

    result = llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                      send=send, sleep=waits.append)
    assert result.text == "ok"
    assert waits == [1.0]

    def denied(url, headers, body, timeout):
        return 401, "bad key"

    with pytest.raises(llm.LLMError) as exc:
        llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                 send=denied, sleep=lambda _s: pytest.fail("a 401 must not be retried"))
    assert exc.value.status == 401


def test_chat_retries_a_dropped_connection(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key-not-real")
    import urllib.error
    calls = {"n": 0}

    def send(url, headers, body, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.URLError("connection reset")
        return 200, json.dumps(_completion("back"))

    result = llm.chat([{"role": "user", "content": "ping"}], model_name="vendor/model",
                      send=send, sleep=lambda _s: None)
    assert result.text == "back"
    assert calls["n"] == 2
