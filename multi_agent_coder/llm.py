"""LLM access for all agents. One small interface so tests can swap in a fake."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable, Protocol

DEFAULT_MODEL = os.environ.get("MAC_MODEL", "claude-sonnet-5-5")


class LLM(Protocol):
    def complete(self, system: str, messages: list[dict]) -> str: ...


class AnthropicLLM:
    """Thin wrapper over the Anthropic Messages API (imported lazily)."""

    def __init__(self, model: str = DEFAULT_MODEL, max_tokens: int = 16000):
        import anthropic  # lazy: tests never need the SDK or an API key

        self._client = anthropic.Anthropic()
        self.model, self.max_tokens = model, max_tokens

    def complete(self, system: str, messages: list[dict]) -> str:
        resp = self._client.messages.create(
            model=self.model, max_tokens=self.max_tokens,
            system=system, messages=messages,
        )
        return "".join(b.text for b in resp.content if b.type == "text")


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# Slugs checked against OpenRouter's public model list.
DEEPSEEK_V4_PRO = "deepseek/deepseek-v4-pro"
GLM_5_3 = "z-ai/glm-5.3"


class LLMError(Exception):
    pass


def assemble_stream(lines) -> dict:
    """Fold OpenRouter's server-sent events into one non-streaming-shaped response.

    Streaming keeps the connection alive during long generations (a single 10-minute
    request gets reset by proxies); keep-alive comments (': ...') are ignored."""
    text, finish = [], None
    for raw in lines:
        line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if "error" in chunk:
            return {"error": chunk["error"]}
        for choice in chunk.get("choices") or []:
            text.append((choice.get("delta") or {}).get("content") or "")
            finish = choice.get("finish_reason") or finish
    return {"choices": [{"message": {"content": "".join(text)}, "finish_reason": finish}]}


def _post(url: str, headers: dict, body: dict, timeout: int = 180) -> dict:
    """`timeout` is per socket read, not for the whole generation."""
    req = urllib.request.Request(url, json.dumps({**body, "stream": True}).encode(), headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return assemble_stream(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise LLMError(f"HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise LLMError(f"network error: {e.reason}") from None
    except OSError as e:  # connection reset, read timeout mid-stream
        raise LLMError(f"network error: {e}") from None


class OpenRouterLLM:
    """OpenAI-compatible chat completions via OpenRouter (any model slug, e.g. deepseek/deepseek-v4-pro).

    The key is read from OPENROUTER_API_KEY, never from code or arguments."""

    def __init__(self, model: str, max_tokens: int = 16000, post: Callable = _post, retries: int = 3,
                 reasoning_effort: str | None = os.environ.get("MAC_REASONING_EFFORT")):
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise LLMError("OPENROUTER_API_KEY is not set")
        self._headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.model, self.max_tokens, self._post, self.retries = model, max_tokens, post, retries
        self.reasoning_effort = reasoning_effort  # low|medium|high: less thinking = fewer tokens spent before the answer

    def complete(self, system: str, messages: list[dict]) -> str:
        body = {"model": self.model, "max_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": system}, *messages]}
        if self.reasoning_effort:
            body["reasoning"] = {"effort": self.reasoning_effort}
        for attempt in range(self.retries):
            try:
                data = self._post(OPENROUTER_URL, self._headers, body)
                break
            except LLMError as e:
                transient = any(str(e).startswith(f"HTTP {c}") for c in (429, 500, 502, 503, 504)) or "network" in str(e)
                if not transient or attempt == self.retries - 1:
                    raise
                time.sleep(2 ** attempt)
        if "error" in data:  # OpenRouter can return 200 with an error object
            raise LLMError(f"{self.model}: {data['error']}")
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"{self.model}: unexpected response shape") from None
        if choice.get("finish_reason") == "length":
            raise LLMError(f"{self.model}: reply cut off at max_tokens={self.max_tokens}; raise it or shorten the task")
        if not text.strip():
            raise LLMError(f"{self.model}: empty reply")
        return text


def make_llm(model: str | None = None, max_tokens: int | None = None) -> LLM:
    """Slugs with a provider prefix ('vendor/model') go through OpenRouter, bare names to Anthropic."""
    model = model or DEFAULT_MODEL
    kw = {"max_tokens": max_tokens} if max_tokens else {}
    return OpenRouterLLM(model, **kw) if "/" in model else AnthropicLLM(model, **kw)
