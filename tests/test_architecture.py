import pytest

from coding_agent import agents
from coding_agent.agents import ARCHITECTURE_AGENTS, PROMPT_FILES, get_agent

TEXT = agents.ARCHITECTURE_FILE.read_text(encoding="utf-8")


def test_architecture_file_has_the_conventions():
    for needle in ("`database.py`", "Celery with Redis", "TanStack Query", "`bun run gen:api`", "`worker.py`"):
        assert needle in TEXT
    assert "BackgroundTasks" in TEXT  # named as not allowed


def test_the_right_agents_get_the_architecture():
    for name in PROMPT_FILES:
        prompt = get_agent(name).system_prompt
        assert ("## Required architecture" in prompt) == (name in ARCHITECTURE_AGENTS), name
        if name in ARCHITECTURE_AGENTS:
            assert TEXT.strip() in prompt


def test_missing_architecture_file_stops_the_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "ARCHITECTURE_FILE", tmp_path / "nope.md")
    with pytest.raises(agents.ArchitectureError):
        get_agent("coder")
    get_agent("product_architect")  # does not need it
