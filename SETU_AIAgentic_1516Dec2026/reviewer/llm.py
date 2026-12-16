"""Chapter 0 (course setup): the single doorway to the model.

Every model call in the course goes through this module. Keeping client
creation and model selection in one place means:

- tests can swap in a fake client (set_client) and run offline;
- Chapter 3 can turn off SDK retries (max_retries=0) so Temporal owns them;
- no model name is ever hard-coded; each role reads it from the environment;
- Chapter 6: every model call gets a trace span (call_model) in one place;
- Chapter 7: every request is redacted here, the last stop before the network;
- one switch (LLM_PROVIDER) picks who answers: Anthropic, or OpenRouter, which
  serves other vendors' models (for example a cheap Chinese model) behind the
  same Anthropic Messages API. So the rest of the course never changes.
- chat() talks to OpenRouter's own chat-completions API: it parses the
  assistant text out of the JSON, turns a stalled socket into LLMTimeout,
  and retries transient failures with exponential backoff.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable

from dotenv import load_dotenv

from reviewer import redact, telemetry

# Load .env once, at import. Real environment variables win over .env values,
# so CI or a shell export can always override the file.
load_dotenv()

# Each role the agent plays maps to the environment variable naming its model.
# Different roles can use different models (e.g. a cheaper planner).
ROLE_ENV_VARS = {
    "review": "REVIEW_MODEL",
    "planner": "PLANNER_MODEL",
    "verifier": "VERIFIER_MODEL",
}

# LLM_PROVIDER -> the environment variable holding that provider's key.
PROVIDERS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
# OpenRouter's Anthropic-compatible endpoint. The SDK appends /v1/messages itself,
# so this must NOT end in /v1.
OPENROUTER_BASE_URL = "https://openrouter.ai/api"
# OpenRouter's own chat-completions API (OpenAI shape). chat() posts here.
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
# These statuses are usually transient: the same request can succeed a moment later.
# Other 4xx (bad key, bad body) will not, so chat() does not retry them.
RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

# send(url, headers, body, timeout) -> (http status, response text). Tests pass a fake.
Send = Callable[[str, dict, dict, float], tuple[int, str]]

# Test hook: when set, get_client() returns this instead of a real client.
_override_client: Any | None = None

# Chapter 3: Temporal activities set this to 0 so Temporal is the only retry
# layer. None keeps the SDK's own default.
_default_max_retries: int | None = None


def set_default_max_retries(max_retries: int | None) -> None:
    """Set the retry count every later get_client() uses when none is passed.

    Chapter 3's Temporal worker passes 0; None goes back to the SDK default."""
    # `global` lets this function rebind the module-level variable instead of
    # creating a local one with the same name.
    global _default_max_retries
    _default_max_retries = max_retries


def set_client(client: Any) -> None:
    """Make get_client() return `client` (used by tests with FakeClient)."""
    global _override_client
    _override_client = client


def reset_client() -> None:
    """Undo set_client() so get_client() builds real clients again."""
    global _override_client
    _override_client = None


def provider() -> str:
    """Which service answers: LLM_PROVIDER, "anthropic" (the default) or "openrouter"."""
    name = os.environ.get("LLM_PROVIDER", "").strip().lower() or "anthropic"
    if name not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER={name!r}; expected one of: {', '.join(PROVIDERS)}")
    return name


def api_key_var() -> str:
    """The name of the environment variable holding the current provider's key."""
    return PROVIDERS[provider()]


def has_api_key() -> bool:
    """True if the current provider's key is set (offline demos check this)."""
    return bool(os.environ.get(api_key_var(), "").strip())


def get_client(max_retries: int | None = None) -> Any:
    """Return an Anthropic SDK client for the current provider, or the test override.

    max_retries=None keeps the SDK's own default. Chapter 3 passes 0 because
    retrying in two layers (SDK and Temporal) multiplies attempts and hides
    failures from the workflow history.
    """
    # Tests installed a fake: hand it back and never touch the network.
    if _override_client is not None:
        return _override_client

    # Imported here, not at module top, so tests never need the real SDK
    # to construct anything.
    import anthropic

    # An explicit argument wins; otherwise fall back to the module-wide default.
    # Still None means "let the SDK decide", so we do not pass the argument at all.
    if max_retries is None:
        max_retries = _default_max_retries
    options = {} if max_retries is None else {"max_retries": max_retries}

    if provider() == "openrouter":
        # Same SDK, different address. OpenRouter wants its key as a bearer token
        # (auth_token=). Passing a credential explicitly also stops the SDK from
        # reading ANTHROPIC_API_KEY, so an Anthropic key is never sent to OpenRouter.
        return anthropic.Anthropic(base_url=OPENROUTER_BASE_URL,
                                   auth_token=os.environ.get("OPENROUTER_API_KEY", "").strip(), **options)
    # anthropic.Anthropic() reads ANTHROPIC_API_KEY from the environment itself.
    return anthropic.Anthropic(**options)


def model(role: str) -> str:
    """Return the model name for `role` ("review", "planner" or "verifier").

    Raises ValueError for an unknown role and RuntimeError if its variable is unset."""
    # A typo in a role name should fail loudly, listing the valid roles.
    if role not in ROLE_ENV_VARS:
        known = ", ".join(sorted(ROLE_ENV_VARS))
        raise ValueError(f"Unknown model role {role!r}; expected one of: {known}")

    # Read the model name from the environment; an empty value counts as missing.
    var = ROLE_ENV_VARS[role]
    value = os.environ.get(var, "").strip()
    if not value:
        raise RuntimeError(
            f"Environment variable {var} is not set. "
            f"Set it in .env (see .env.example) to choose the {role} model."
        )
    return value


def redact_request(request: dict) -> dict:
    """A copy with the system prompt, every message and every tool result redacted
    (Chapter 7). The caller's conversation keeps the real text; only this copy is sent."""
    # The Redactor for the current review. Using the same one for every call keeps
    # placeholders stable, so a name becomes the same placeholder each time.
    r = redact.current()
    # A shallow copy: we replace keys on `out` and never mutate the caller's dict.
    out = dict(request)
    if isinstance(out.get("system"), str):
        out["system"] = r.redact(out["system"], "text")
    # Only "user" turns carry outside text (the task and tool results). Assistant
    # turns were written by the model from already-redacted input, so they pass as is.
    # {**m, "content": ...} copies the message dict with one key replaced.
    out["messages"] = [{**m, "content": _redact_content(r, m["content"])} if m.get("role") == "user" else m
                       for m in request.get("messages", [])]
    return out


def _redact_content(r: "redact.Redactor", content: Any) -> Any:
    """Redact one message's content: a plain string, or a list of content blocks.

    Returns new blocks; the originals are left untouched."""
    # Anthropic message content is either a string or a list of typed blocks.
    if isinstance(content, str):
        return r.redact(content, "text")
    # Block shapes: {"type": "text", "text": ...} and
    # {"type": "tool_result", "tool_use_id": ..., "content": ...}. Other block types,
    # and tool results whose content is a list rather than a string, pass unchanged.
    blocks = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            block = {**block, "text": r.redact(block["text"], "text")}
        elif isinstance(block, dict) and block.get("type") == "tool_result" and isinstance(block.get("content"), str):
            block = {**block, "content": r.redact(block["content"], "auto")}  # code-aware for file listings
        blocks.append(block)
    return blocks


def count_tokens(client: Any, **request: Any) -> Any:
    """Ask the API how many input tokens `request` would use; the result has .input_tokens.

    The request is redacted first, so counting sends nothing the real call would not."""
    request = redact_request(request)
    if provider() == "openrouter":
        # OpenRouter has no token-counting endpoint, and every vendor's tokenizer
        # differs. So we estimate from the request's size: code averages roughly
        # 3-4 characters per token, and dividing by 3 errs high, so the harness
        # trims a little early rather than sending a prompt that overflows.
        return SimpleNamespace(input_tokens=len(json.dumps(request, default=str)) // 3)
    return client.messages.count_tokens(**request)


def call_model(client: Any, **request: Any) -> Any:
    """client.messages.create(**request), redacted, inside a span with model, tokens and stop reason."""
    # Redact first: everything below, including the span, sees only the redacted copy.
    request = redact_request(request)
    model_name = request.get("model", "")
    # Chapter 6: the span is named and tagged with OpenTelemetry's GenAI conventions,
    # so trace viewers such as Langfuse recognise it as a model call.
    with telemetry.span(f"chat {model_name}", {"gen_ai.operation.name": "chat",
                                                "gen_ai.provider.name": provider()}) as span:
        # record_content stores prompt and answer only when TRACE_CONTENT=on.
        telemetry.record_content(span, "gen_ai.prompt", request.get("messages"))
        response = client.messages.create(**request)
        telemetry.record_model_call(span, model_name, response.usage, response.stop_reason)
        telemetry.record_content(span, "gen_ai.completion", response.content)
        return response


def require_api_key() -> None:
    """Exit with a clear message if the current provider's key is missing
    (ANTHROPIC_API_KEY, or OPENROUTER_API_KEY when LLM_PROVIDER=openrouter).

    Demos that call a real model call this first, so a missing key fails
    before any work starts instead of deep inside an SDK stack trace.
    """
    if not has_api_key():
        sys.exit(
            f"This demo calls a real model and needs {api_key_var()} (LLM_PROVIDER={provider()}).\n"
            "Copy .env.example to .env and fill in your key, then try again."
        )


def is_context_overflow(exc: BaseException) -> bool:
    """True if the API refused a request because the prompt was too long."""
    import anthropic

    # The SDK has no dedicated exception for this, so we match a 400 Bad Request
    # by its message text.
    text = str(exc).lower()
    return isinstance(exc, anthropic.BadRequestError) and (
        "too long" in text or "context window" in text or "context length" in text)


class OutOfCredits(RuntimeError):
    """The provider refused a call because the account has no balance left.

    Chapter 3, docs/TEMPORAL_PLAN.md section 7: unlike a bad key, a top-up fixes it, so a
    durable run pauses and waits instead of failing."""


# Anthropic reports an empty balance as a plain 400, so the message is all there is to match.
# OpenRouter uses HTTP 402, which needs no text match.
_NO_BALANCE_TEXT = ("credit balance is too low", "credit balance too low", "insufficient credit",
                    "insufficient_quota", "out of credits")


def is_out_of_credit(exc: BaseException) -> bool:
    """True if `exc` means the account is out of credit (Anthropic or OpenRouter).

    The one place that knows what an empty balance looks like. An unknown 400 is NOT matched:
    it stays a non-retryable failure."""
    if isinstance(exc, OutOfCredits):  # already classified (e.g. the lab aid)
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status == 402:
        return True
    text = str(exc).lower()
    return status in (None, 400) and any(marker in text for marker in _NO_BALANCE_TEXT)


def forced_tool_call(role: str, system: str, messages: list[dict], tool: dict,
                     max_tokens: int = 8000) -> tuple[dict | None, int]:
    """One model call that must answer through `tool`. Returns (tool input or None, tokens).

    Forcing tool_choice is the cleanest way to get a structured answer, but
    some models refuse it (for example models whose thinking is always on).
    Then we ask once more with tool_choice "auto" and an explicit instruction.
    """
    import anthropic

    # The settings both attempts share; only system and tool_choice differ.
    client = get_client()
    request = {"model": model(role), "max_tokens": max_tokens, "messages": messages, "tools": [tool]}
    # First attempt: tool_choice {"type": "tool", "name": ...} forces that one tool.
    try:
        response = call_model(
            client, **request, system=system, tool_choice={"type": "tool", "name": tool["name"]})
    except anthropic.BadRequestError as exc:
        # Any other bad request is a real bug, so let it propagate.
        if "tool_choice" not in str(exc):
            raise
        # Fallback: let the model choose ("auto") but tell it plainly to use the tool.
        response = call_model(
            client, **request, system=f"{system}\n\nAnswer only by calling the {tool['name']} tool.",
            tool_choice={"type": "auto"})
    tokens = response.usage.input_tokens + response.usage.output_tokens
    # The answer is the input of the tool_use block that named our tool. A tool_use
    # block carries .name and .input (the arguments as a dict, already parsed from JSON).
    for block in response.content:
        if block.type == "tool_use" and block.name == tool["name"]:
            return block.input, tokens
    # The model answered in text only (possible in the "auto" fallback).
    return None, tokens


class LLMTimeout(TimeoutError):
    """OpenRouter did not answer before this attempt's deadline."""


class LLMError(RuntimeError):
    """OpenRouter refused the call, or every retry failed. `status` is the HTTP code, if any."""

    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ChatResult:
    """The assistant text and token counts parsed from one chat completion."""

    text: str
    model: str
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    tool_calls: tuple[dict, ...] = ()


def _backoff_seconds(retry: int) -> float:
    """Seconds to wait before retry number `retry` (1, 2, 4, ... capped at 16).

    Doubling spreads retries: a short blip recovers on the first wait, and a
    longer outage is not hit again at the same rate."""
    return min(16.0, 2.0 ** (retry - 1))


def _as_int(value: Any) -> int:
    """Token counts arrive as ints; anything else counts as zero rather than crashing the parse."""
    return value if isinstance(value, int) else 0


def _message_text(content: Any) -> str:
    """Assistant content is a string, or a list of parts (some models split text that way)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                # OpenAI-style {"type": "text", "text": "..."} and a few vendor variants.
                piece = part.get("text", part.get("content", ""))
                parts.append(piece if isinstance(piece, str) else "")
        return "".join(parts)
    return str(content)


def parse_chat_response(payload: Any) -> ChatResult:
    """Pull the assistant reply out of an OpenRouter chat-completion body.

    A payload that is an error object, or that has no choices, is a failed call:
    raising here keeps the caller from indexing into a shape the API did not send.
    """
    if not isinstance(payload, dict):
        raise LLMError(None, "OpenRouter response was not a JSON object")
    error = payload.get("error")
    if error:
        message = error.get("message") if isinstance(error, dict) else str(error)
        raise LLMError(None, f"OpenRouter error: {message}")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise LLMError(None, "OpenRouter response had no choices")
    choice = choices[0]
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    calls = tuple(call for call in (message.get("tool_calls") or []) if isinstance(call, dict))
    return ChatResult(
        text=_message_text(message.get("content")),
        model=str(payload.get("model") or ""),
        finish_reason=choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None,
        input_tokens=_as_int(usage.get("prompt_tokens")),
        output_tokens=_as_int(usage.get("completion_tokens")),
        tool_calls=calls,
    )


def _redact_chat_content(r: "redact.Redactor", content: Any) -> Any:
    """Redact one OpenAI-style message: a string, or a list of text parts."""
    if isinstance(content, str):
        return r.redact(content, "text")
    if not isinstance(content, list):
        return content
    blocks = []
    for block in content:
        if isinstance(block, str):
            blocks.append(r.redact(block, "text"))
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            blocks.append({**block, "text": r.redact(block["text"], "text")})
        else:
            blocks.append(block)
    return blocks


def _messages_for_wire(messages: list[dict]) -> list[dict]:
    """A copy of `messages` safe to send. Assistant turns stay as the model wrote them."""
    # Same rule as redact_request: only outside text is redacted. Assistant text was
    # produced from already-redacted input.
    r = redact.current()
    outgoing = []
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant":
            content = _redact_chat_content(r, content)
        outgoing.append({**message, "content": content})
    return outgoing


def _openrouter_send(url: str, headers: dict, body: dict, timeout: float) -> tuple[int, str]:
    """POST JSON and return (status, body). A stalled socket becomes LLMTimeout.

    urllib turns HTTP errors into exceptions; we want the status code so the
    retry loop can tell a 429 (try again) from a 401 (do not).
    """
    data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except TimeoutError as exc:
        raise LLMTimeout(f"OpenRouter timed out after {timeout:g}s") from exc
    except urllib.error.URLError as exc:
        # urllib wraps socket timeouts in URLError instead of letting TimeoutError out.
        if isinstance(exc.reason, TimeoutError):
            raise LLMTimeout(f"OpenRouter timed out after {timeout:g}s") from exc
        raise


def chat(messages: list[dict], *, role: str = "review", model_name: str | None = None,
         timeout: float = 60.0, max_attempts: int = 4, max_tokens: int = 1024,
         temperature: float | None = None, tools: list[dict] | None = None, send: Send | None = None,
         sleep: Callable[[float], None] | None = None) -> ChatResult:
    """One OpenRouter chat completion. Returns the parsed assistant message.

    The key is OPENROUTER_API_KEY. The model is `model_name`, or the model for
    `role` (REVIEW_MODEL by default). Each attempt waits at most `timeout`
    seconds. Timeouts, connection failures and retryable HTTP statuses wait
    1s, 2s, 4s, ... before the next try. A 4xx other than those fails at once.

    `send` and `sleep` are the seams tests replace so nothing waits on the network.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Add it to .env (see .env.example), then try again."
        )
    chosen = (model_name or "").strip() or model(role)
    payload: dict[str, Any] = {
        "model": chosen,
        "messages": _messages_for_wire(messages),
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if tools:  # OpenAI-style tool definitions (reviewer/tool_specs.py to_openai)
        payload["tools"] = tools
    # Bearer token, never written into the JSON body, so a logged payload cannot leak it.
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    sender = send or _openrouter_send
    pause = sleep or time.sleep
    last_timeout: LLMTimeout | None = None
    last_error: LLMError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            status, raw = sender(OPENROUTER_CHAT_URL, headers, payload, timeout)
        except LLMTimeout as exc:
            last_timeout = exc
            if attempt == max_attempts:
                raise
            pause(_backoff_seconds(attempt))
            continue
        except urllib.error.URLError as exc:
            last_error = LLMError(None, f"OpenRouter connection failed: {exc.reason}")
            if attempt == max_attempts:
                raise last_error from exc
            pause(_backoff_seconds(attempt))
            continue
        if status in RETRYABLE_STATUS:
            last_error = LLMError(status, f"OpenRouter HTTP {status}: {raw[:300]}")
            if attempt == max_attempts:
                raise last_error
            pause(_backoff_seconds(attempt))
            continue
        if status >= 400:
            # A bad key or a bad request will fail the same way on every try.
            raise LLMError(status, f"OpenRouter HTTP {status}: {raw[:300]}")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as exc:
            raise LLMError(status, "OpenRouter returned a body that was not JSON") from exc
        return parse_chat_response(parsed)
    raise last_timeout or last_error or LLMError(None, "OpenRouter call failed")


def main(argv: list[str] | None = None) -> None:
    """Send one prompt: python -m reviewer.llm "your prompt"."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        sys.exit(
            "Set OPENROUTER_API_KEY in .env (see .env.example).\n"
            "Set REVIEW_MODEL to an OpenRouter model id, or pass the prompt after the key is set:\n"
            '  python -m reviewer.llm "Reply with the single word pong."'
        )
    prompt = " ".join(args).strip() or "Reply with the single word pong."
    result = chat([{"role": "user", "content": prompt}])
    print(result.text)


if __name__ == "__main__":
    main()
