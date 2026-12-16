"""Chapter 3, Topic 28 (Chapter 7, redaction): save an agent run at a step boundary, and load it back.

docs/TEMPORAL_PLAN.md sections 5 and 6. A checkpoint is plain JSON: the message list,
the budget counters, the loop guard's call history and the run so far. Three rules:

- Take one only between steps (harness.resume_agent's on_checkpoint), when every tool_use
  already has its tool_result.
- Never overwrite one. Each save gets a new key, so a retry that dies half way cannot
  damage the last good checkpoint. The caller keeps only the newest pointer.
- It holds repository code, so it is redacted on the way out, like every other store.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from reviewer import redact
from reviewer.harness import AgentContext, AgentState, Run, Step
from reviewer.tools import REPO_ROOT

VERSION = 1


def _plain(block: Any) -> dict:
    """One message block as a dict: the SDK's block objects (or the test fakes) become dicts."""
    if isinstance(block, dict):
        return block
    if hasattr(block, "model_dump"):  # the Anthropic SDK's pydantic models
        return block.model_dump(exclude_none=True)
    return dataclasses.asdict(block)


def plain_messages(messages: list[dict]) -> list[dict]:
    """The conversation with every assistant block turned into a dict, ready for json.dumps."""
    return [{**m, "content": [_plain(b) for b in m["content"]]}
            if m["role"] == "assistant" and isinstance(m["content"], list) else m for m in messages]


def dump(ctx: AgentContext, state: AgentState, extra: dict | None = None) -> dict:
    """The whole run as JSON-ready data. Redaction is the caller's last step (see save()).

    `extra` is state the loop does not own, e.g. compliance's set of retrieved controls."""
    run = state.run
    return {"version": VERSION, "extra": extra or {}, "messages": plain_messages(state.messages), "labels": state.labels,
            "repaired": state.repaired,
            "budget": {"steps": ctx.budget.steps, "tokens": ctx.budget.tokens},
            "hooks": {"seen": ctx.hooks.seen, "history": ctx.hooks.history},
            "run": {"stop_reason": run.stop_reason, "report": run.report, "tokens": run.tokens,
                    "detail": run.detail, "steps": [dataclasses.asdict(s) for s in run.steps]}}


def load(ctx: AgentContext, data: dict) -> AgentState:
    """Rebuild the state from dump() output, and put the counters back on ctx's budget and hooks.

    ctx itself (prompt, tools, validator, client) is built fresh by the caller: only counters
    are restored, so a resumed run cannot start with a different allow-list or limits."""
    if data.get("version") != VERSION:
        raise ValueError(f"checkpoint version {data.get('version')!r} is not {VERSION}")
    ctx.budget.steps, ctx.budget.tokens = data["budget"]["steps"], data["budget"]["tokens"]
    ctx.hooks.seen, ctx.hooks.history = dict(data["hooks"]["seen"]), list(data["hooks"]["history"])
    saved = data["run"]
    run = Run(saved["stop_reason"], saved["report"], [Step(**s) for s in saved["steps"]],
              saved["tokens"], saved["detail"])
    return AgentState(data["messages"], dict(data["labels"]), data["repaired"], run)


def runs_dir() -> Path:
    """Where checkpoints live: CHECKPOINT_DIR, else work/runs. One folder per workflow id."""
    return Path(os.environ.get("CHECKPOINT_DIR") or REPO_ROOT / "work" / "runs")


def save(run_id: str, name: str, label: str, data: dict) -> dict:
    """Write one checkpoint of agent `name` in run `run_id`; return its pointer.

    `label` makes the key unique, e.g. "0003-a2" for step 3 of attempt 2: a retry that
    redoes step 3 writes a new file instead of replacing the old one.

    The pointer ({"key", "sha256"}) is small enough for a workflow history. The data is
    redacted first, and the file is written whole or not at all (temp file, then rename)."""
    text = json.dumps(redact.current().redact_obj(data), sort_keys=True)
    key = f"{run_id}/{name}/{label}.json"
    path = runs_dir() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(text)
    temp.replace(path)
    return {"key": key, "sha256": hashlib.sha256(text.encode()).hexdigest()}


def fetch(pointer: dict) -> dict:
    """Read the checkpoint a pointer names; raise ValueError if it is missing or changed."""
    # The key is joined to a folder, so refuse anything that could leave it.
    path = (runs_dir() / pointer["key"]).resolve()
    if runs_dir().resolve() not in path.parents:
        raise ValueError(f"checkpoint key {pointer['key']!r} is outside the checkpoint folder")
    if not path.exists():
        raise ValueError(f"checkpoint {pointer['key']!r} not found")
    text = path.read_text()
    if hashlib.sha256(text.encode()).hexdigest() != pointer["sha256"]:
        raise ValueError(f"checkpoint {pointer['key']!r} does not match its hash")
    return json.loads(text)
