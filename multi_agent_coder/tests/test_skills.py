import json

import pytest

import skills
from agents.frontend import FrontendAgent
from tests.test_agents import FakeLLM, files, spec
from agents.backend import BackendAgent


def test_impeccable_submodule_loads():
    s = skills.load_skill("impeccable")
    assert s.name == "impeccable" and "critique" in s.references() and "craft-floor" in s.references()
    assert "{{" not in s.body  # built skill, not the source template


def test_playbook_name_is_validated():
    s = skills.load_skill("impeccable")
    for bad in ("../SKILL", "nope", "a/b", ""):
        with pytest.raises(skills.SkillError):
            s.reference(bad)


def test_frontend_gets_skill_on_every_run(tmp_path):
    llm = SpyLLM(files(("index.html", "<h1>x</h1>")), files(("index.html", "<h1>y</h1>")))
    agent = FrontendAgent(llm, command="critique")
    agent.build(spec(), tmp_path)
    agent.build(spec(), tmp_path)
    assert len(llm.systems) == 2
    for system in llm.systems:
        assert "# Skill: impeccable" in system and "## Playbook: craft-floor" in system
        assert "## Playbook: critique" in system and "You have no shell" in system


def test_retry_attempts_also_carry_skill(tmp_path):
    llm = SpyLLM("not json", files(("a.html", "x")))
    FrontendAgent(llm).build(spec(), tmp_path)
    assert all("# Skill: impeccable" in s for s in llm.systems) and len(llm.systems) == 2


def test_missing_submodule_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setitem(skills.SKILL_DIRS, "impeccable", tmp_path / "missing")
    llm = SpyLLM(files(("a.html", "x")))
    with pytest.raises(skills.SkillError, match="submodule"):
        FrontendAgent(llm).build(spec(), tmp_path)
    assert llm.systems == []  # model was never called without the skill


def test_bad_command_rejected():
    with pytest.raises(skills.SkillError):
        FrontendAgent(FakeLLM(), command="../../etc")


def test_backend_unaffected_by_skill_mechanism(tmp_path):
    llm = SpyLLM(files(("a.py", "x=1\n")))
    BackendAgent(llm).build(spec(), tmp_path)
    assert "# Skill:" not in llm.systems[0]


class SpyLLM(FakeLLM):
    def __init__(self, *replies):
        super().__init__(*replies)
        self.systems = []

    def complete(self, system, messages):
        self.systems.append(system)
        return super().complete(system, messages)
