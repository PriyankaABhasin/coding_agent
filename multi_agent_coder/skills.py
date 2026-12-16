"""Skill loading. A skill is a vendored Claude-Code-style skill folder (SKILL.md + reference/*.md).

Skills live in git submodules under vendor/. Loading fails LOUDLY if the submodule is
missing, so an agent that requires a skill can never silently run without it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "vendor"

SKILL_DIRS = {  # skill name -> folder containing SKILL.md
    "impeccable": VENDOR / "impeccable" / "plugin" / "skills" / "impeccable",
}

# The harness has no shell, but the skill's setup steps assume one. Tell the model what to do instead.
ADAPTER = """## Runtime notes for this system
- You have no shell. Skip every step that runs `impeccable ...` launcher commands (`context`, `shot`, `pin`, live mode, hooks); \
read PRODUCT.md / DESIGN.md content only if it is given to you, otherwise work from the brief and architecture spec.
- Playbooks loaded for this run are included below. A playbook that is not included is not available: do not claim to have followed it.
- Your output format is the one required by the task prompt (JSON with files), not the skill's chat style."""


class SkillError(Exception):
    pass


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    dir: Path

    def references(self) -> list[str]:
        return sorted(p.stem for p in (self.dir / "reference").glob("*.md"))

    def reference(self, name: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", name) or name not in self.references():
            raise SkillError(f"skill '{self.name}' has no playbook '{name}'")
        return (self.dir / "reference" / f"{name}.md").read_text(encoding="utf-8")

    def prompt(self, playbooks: tuple[str, ...] = ()) -> str:
        """Text appended to an agent's system prompt: skill body, always-on playbooks, requested ones."""
        parts = [f"# Skill: {self.name}\n\n{self.body.strip()}", ADAPTER]
        for ref in dict.fromkeys(("craft-floor", *playbooks)):  # craft-floor is mandatory before any UI edit
            parts.append(f"## Playbook: {ref}\n\n{self.reference(ref).strip()}")
        return "\n\n".join(parts)


def load_skill(name: str) -> Skill:
    d = SKILL_DIRS.get(name)
    if d is None:
        raise SkillError(f"unknown skill '{name}'")
    f = d / "SKILL.md"
    if not f.is_file():
        raise SkillError(f"skill '{name}' not found at {f}. The git submodule is not checked out: "
                         "run `git submodule update --init --recursive`.")
    m = re.match(r"---\n(.*?)\n---\n(.*)", f.read_text(encoding="utf-8"), re.S)
    if not m:
        raise SkillError(f"{f}: missing frontmatter")
    meta = dict(re.findall(r'^([\w-]+):\s*"?(.*?)"?\s*$', m.group(1), re.M))
    if meta.get("name") != name:
        raise SkillError(f"{f}: frontmatter name '{meta.get('name')}' != '{name}'")
    return Skill(name, meta.get("description", ""), m.group(2), d)
