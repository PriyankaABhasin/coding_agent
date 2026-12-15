"""LLM access for all agents. One small interface so tests can swap in a fake."""
from __future__ import annotations

import os
from typing import Protocol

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
