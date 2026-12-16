"""Shared agent plumbing: ask the model for JSON, parse it, retry on bad output."""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any

from llm import LLM
from skills import load_skill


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
    # Skills (vendored submodules) that are injected into the system prompt on EVERY run.
    required_skills: tuple[str, ...] = ()
    skill_playbooks: tuple[str, ...] = ()  # extra playbooks to load for this run

    def __init__(self, llm: LLM):
        self.llm = llm

    @property
    @abstractmethod
    def system_prompt(self) -> str: ...

    @abstractmethod
    def parse(self, data: dict) -> Any: ...

    def full_system_prompt(self, extra: str = "") -> str:
        # Loaded per call (not cached at import) and raises if a skill is missing:
        # an agent must never run without the skills it requires.
        skills = [load_skill(n).prompt(self.skill_playbooks) for n in self.required_skills]
        return "\n\n".join([self.system_prompt, extra, *skills]) if extra else "\n\n".join([self.system_prompt, *skills])

    def ask(self, user_prompt: str, extra_system: str = "") -> Any:
        system = self.full_system_prompt(extra_system)
        messages = [{"role": "user", "content": user_prompt}]
        last_err = ""
        for _ in range(self.max_attempts):
            reply = self.llm.complete(system, messages)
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
