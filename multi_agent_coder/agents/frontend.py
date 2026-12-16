"""Frontend agent (thin): builds UI files from an ArchitectureSpec.

Its one hard requirement is the `impeccable` design skill (git submodule in
vendor/impeccable), which Agent.ask injects on every run. Nothing else about
this agent is built out yet.
"""
from __future__ import annotations

from pathlib import Path

from agents.architect import ArchitectureSpec
from agents.backend import BackendAgent
from base import Agent
from skills import SkillError, load_skill

SYSTEM = """You are a senior frontend engineer and product designer. Build the user interface for the
architecture spec you are given, following the design skill below.

Rules:
- Cover the spec's user flows and call only the endpoints the spec defines.
- Accessible, responsive, production-quality code; no placeholder lorem ipsum for core UI.
- Do not write backend or test code.

Reply with ONE JSON object only: {"files": [{"path": "relative/posix/path", "content": "..."}]}.
Paths must be relative, inside the project, no '..'."""


class FrontendAgent(Agent):
    name = "frontend"
    system_prompt = SYSTEM
    required_skills = ("impeccable",)

    def __init__(self, llm, command: str | None = None):
        """`command` selects an impeccable playbook (e.g. 'shape', 'critique', 'polish') for this run."""
        super().__init__(llm)
        if command:
            load_skill("impeccable").reference(command)  # fail early on a bad command name
            self.skill_playbooks = (command,)

    # Same file-output contract and safety checks as the backend agent.
    parse = BackendAgent.parse
    _check = staticmethod(lambda path, content: None)

    def build(self, spec: ArchitectureSpec, out_dir: str | Path, request: str = "Build the UI.") -> list[str]:
        files = self.ask(f"{request}\n\nArchitecture spec (JSON):\n{spec.to_json()}")
        root = Path(out_dir).resolve()
        for rel, content in files.items():
            target = (root / rel).resolve()
            if root not in target.parents:
                raise ValueError(f"unsafe path '{rel}'")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        return sorted(files)
