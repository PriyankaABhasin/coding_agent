"""Chapter 0 (course setup): a scripted fake of the Anthropic client.

Tests run offline, with no API key, by installing FakeClient through
reviewer.llm.set_client(). It mimics only what the course uses:

- client.messages.create(**kwargs) -> a message with .content, .stop_reason,
  .usage.input_tokens and .usage.output_tokens
- client.messages.count_tokens(**kwargs) -> an object with .input_tokens

Each create() call returns the next response from the script. Every request
is recorded (deep-copied) so tests can assert on exactly what the model saw.

A script entry is one of:
    "some text"                                  -> a plain text reply
    {"text": "...", "tool_uses": [{"name": ..., "input": {...}, "id": ...}],
     "input_tokens": 12, "output_tokens": 7}     -> any mix; all keys optional
    a FakeMessage built by hand
    an exception instance                        -> raised by create() (API errors)
"""

from __future__ import annotations

import copy
import dataclasses
import json
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    name: str
    input: dict
    id: str
    type: str = "tool_use"


@dataclass
class Usage:
    input_tokens: int = 10
    output_tokens: int = 5


@dataclass
class FakeMessage:
    content: list
    stop_reason: str
    usage: Usage = field(default_factory=Usage)
    model: str = "fake-model"
    role: str = "assistant"


@dataclass
class TokenCount:
    input_tokens: int


def _to_json(obj: Any) -> Any:
    """json.dumps fallback: agents append our dataclass blocks to messages."""
    if dataclasses.is_dataclass(obj):
        return dataclasses.asdict(obj)
    return str(obj)


class _Messages:
    """The client.messages namespace; holds the script and the request log."""

    def __init__(self, owner: "FakeClient"):
        self._owner = owner

    def create(self, **kwargs: Any) -> FakeMessage:
        owner = self._owner
        owner.requests.append(copy.deepcopy(kwargs))
        if not owner.script:
            raise AssertionError(
                f"FakeClient script exhausted: create() call #{len(owner.requests)} "
                "has no scripted response left."
            )
        response = owner._build(owner.script.pop(0))
        response.model = kwargs.get("model", response.model)
        return response

    def count_tokens(self, **kwargs: Any) -> TokenCount:
        owner = self._owner
        owner.count_requests.append(copy.deepcopy(kwargs))
        override = owner.token_count
        if callable(override):
            return TokenCount(input_tokens=override(kwargs))
        if override is not None:
            return TokenCount(input_tokens=override)
        # Rough rule of thumb (~4 characters per token) is enough for tests
        # that only care whether a budget grows or is exceeded.
        text = json.dumps(kwargs.get("messages", []), default=_to_json)
        return TokenCount(input_tokens=len(text) // 4)


class FakeClient:
    """Stands in for anthropic.Anthropic in offline tests."""

    def __init__(
        self,
        script: list | None = None,
        token_count: int | Callable[[dict], int] | None = None,
    ):
        self.script: list = list(script or [])
        self.token_count = token_count
        self.requests: list[dict] = []        # every messages.create kwargs
        self.count_requests: list[dict] = []  # every messages.count_tokens kwargs
        self._next_id = 0
        self.messages = _Messages(self)

    def _new_id(self) -> str:
        self._next_id += 1
        return f"toolu_fake_{self._next_id}"

    def _build(self, entry: Any) -> FakeMessage:
        if isinstance(entry, BaseException):
            raise entry
        if isinstance(entry, FakeMessage):
            return entry
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict):
            raise TypeError(f"Unsupported script entry: {entry!r}")

        blocks: list = []
        if entry.get("text") is not None:
            blocks.append(TextBlock(text=entry["text"]))
        for call in entry.get("tool_uses", []):
            blocks.append(ToolUseBlock(
                name=call["name"],
                input=call.get("input", {}),
                id=call.get("id") or self._new_id(),
            ))

        has_tools = any(b.type == "tool_use" for b in blocks)
        default_stop = "tool_use" if has_tools else "end_turn"
        return FakeMessage(
            content=blocks,
            stop_reason=entry.get("stop_reason", default_stop),
            usage=Usage(
                input_tokens=entry.get("input_tokens", 10),
                output_tokens=entry.get("output_tokens", 5),
            ),
        )


class FakeKB:
    """Chapter 8: an in-memory stand-in for the pgvector knowledge base.

    Install with reviewer.kb.retrieve.set_backend(FakeKB(...)). It ranks
    controls by how many query words they share, so tests need neither a
    database nor an embedding model. `searches` records every call."""

    def __init__(self, controls: list[dict]):
        self.controls = controls  # each {"framework", "id", "title", "text"}
        self.searches: list[tuple] = []

    @classmethod
    def from_sources(cls, root) -> "FakeKB":
        from reviewer.kb.chunk import chunk_sources

        seen: dict[tuple, dict] = {}
        for c in chunk_sources(root):
            seen.setdefault((c.framework, c.control_id), {"framework": c.framework, "id": c.control_id,
                                                          "title": c.title, "text": c.text})
        return cls(list(seen.values()))

    def search(self, query: str, framework: str | None, k: int) -> list[dict]:
        import re

        self.searches.append((query, framework, k))
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        pool = [c for c in self.controls if not framework or c["framework"] == framework.upper()]

        def overlap(c):
            return len(words & set(re.findall(r"[a-z0-9]+", f"{c['title']} {c['text']}".lower())))

        ranked = sorted(pool, key=lambda c: -overlap(c))[:k]
        return [{**c, "text": c["text"][:300], "distance": round(1 - overlap(c) / max(len(words), 1), 4)}
                for c in ranked]

    def known(self) -> set[tuple[str, str]]:
        return {(c["framework"], c["id"]) for c in self.controls}
