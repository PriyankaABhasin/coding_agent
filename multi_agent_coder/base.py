"""Shared agent plumbing: ask the model for JSON, parse it, retry on bad output."""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any

from llm import LLM


class AgentError(Exception):
    pass


def extract_json(text: str) -> Any:
    """Parse JSON from a reply, tolerating ```json fences and surrounding prose."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    candidate = m.group(1) if m else text
    start, end = candidate.find("{"), candidate.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in reply")
    return json.loads(candidate[start:end + 1])


class Agent(ABC):
    """Subclasses supply a system prompt, a user prompt, and `parse` (which
    validates the JSON and raises ValueError with a message the model can act on)."""

    name = "agent"
    max_attempts = 3

    def __init__(self, llm: LLM):
        self.llm = llm

    @property
    @abstractmethod
    def system_prompt(self) -> str: ...

    @abstractmethod
    def parse(self, data: dict) -> Any: ...

    def ask(self, user_prompt: str) -> Any:
        messages = [{"role": "user", "content": user_prompt}]
        last_err = ""
        for _ in range(self.max_attempts):
            reply = self.llm.complete(self.system_prompt, messages)
            try:
                return self.parse(extract_json(reply))
            except (ValueError, KeyError, TypeError) as e:
                # Feed the exact problem back so the model can fix it, not guess.
                last_err = str(e)
                messages += [
                    {"role": "assistant", "content": reply},
                    {"role": "user", "content": f"Your output was rejected: {last_err}\n"
                                                "Reply again with the corrected JSON object only."},
                ]
        raise AgentError(f"{self.name}: gave up after {self.max_attempts} attempts: {last_err}")
