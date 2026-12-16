"""The whole flow for one request: PRD agents, then the orchestrator, then (optionally) the coder.

    product_architect  ->  backend, frontend, data_modelling (at the same time)
                       ->  orchestrator (reconciles all PRDs)  ->  coder (writes the code)

Each agent gets its own work folder. Its final message is saved as its PRD in <run>/prds/.
The coder works in <run>/app. Every event of every agent goes to `emit(event)` with the agent name.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from . import loop
from .agents import get_agent
from .prds import CODER_TASK, build_user_message
from .store import RunStore

Emit = Callable[[dict[str, Any]], None]

PRD_FILE = {  # agent -> file in <run>/prds/
    "product_architect": "01_product_prd.md",
    "backend": "02_backend_prd.md",
    "frontend": "02_frontend_prd.md",
    "data_modelling": "02_data_prd.md",
    "orchestrator": "03_reconciliation_prd.md",
}
NO_QUESTIONS = (
    "\n\nNo person can answer questions in this run. Do not ask questions. "
    "Where you would ask, use the default that you would offer, and write it as an ASSUMPTION in the PRD. "
    "Write the PRD to files in the workspace with write_file."
)
TASKS = {
    "product_architect": "Write the Product PRD for the request below.\n\n<request>\n{request}\n</request>",
    "backend": "Write the Backend PRD. Use the Product PRD below.",
    "frontend": "Write the Frontend PRD. Use the Product PRD below.",
    "data_modelling": "Write the Data Modelling PRD. Use the Product PRD below.",
    "orchestrator": "Reconcile the PRDs below. Write the Reconciliation PRD.",
}
STAGES: list[list[str]] = [["product_architect"], ["backend", "frontend", "data_modelling"], ["orchestrator"]]
MAX_REQUEST_CHARS = 4000


def planned_agents(include_coder: bool) -> list[str]:
    return [a for stage in STAGES for a in stage] + (["coder"] if include_coder else [])


def save_prd(agent: str, result: Any, workspace: Path, prds: Path) -> None:
    """Keep the PRD of an agent for the agents after it.

    An agent can write its PRD to files with write_file, and then give only a short summary as its
    final message. So the .md files that it wrote are the PRD. If it wrote none, its final message is the PRD.
    """
    files = [f for f in result.files_written if f.endswith(".md") and (workspace / f).is_file()]
    if files:
        target = prds / PRD_FILE[agent].removesuffix(".md")
        for name in files:
            copy = target / Path(name).name
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text((workspace / name).read_text(encoding="utf-8"), encoding="utf-8")
    elif result.final_text:
        (prds / PRD_FILE[agent]).write_text(result.final_text + "\n", encoding="utf-8")


def agent_job(agent: str, request: str, run_dir: Path) -> tuple[str, Path]:
    """The first user message and the workspace of an agent. The same for the local run and the Temporal run."""
    prds = run_dir / "prds"
    if agent == "coder":
        return build_user_message(CODER_TASK, [prds]), run_dir / "app"
    task = TASKS[agent].format(request=request.strip()) + NO_QUESTIONS
    return build_user_message(task, [prds] if prds.is_dir() and any(prds.rglob("*.md")) else []), run_dir / "work" / agent


def prd_text(agent: str, prds: Path) -> str:
    """The PRD of an agent as one text (it is one file, or a folder of files)."""
    target = prds / PRD_FILE[agent]
    if target.is_file():
        return target.read_text(encoding="utf-8")
    folder = prds / PRD_FILE[agent].removesuffix(".md")
    return "\n\n".join(f.read_text(encoding="utf-8") for f in sorted(folder.glob("*.md"))) if folder.is_dir() else ""


def result_record(result: Any) -> dict[str, Any]:
    """The small record of how an agent ended. It is what the parent flow and the page need."""
    return {"status": result.status, "error": result.error, "turns": result.turns, "usage": dict(result.usage),
            "files": len(result.files_written)}


def stage_status(result_status: str) -> str:
    return "done" if result_status == "done" else ("stopped" if result_status == "stopped" else "failed")


def run_pipeline(
    request: str,
    run_dir: Path,
    *,
    client: Any,
    model: str,
    compat: bool,
    include_coder: bool,
    emit: Emit,
    cancel: threading.Event,
    max_turns: int = 25,
    max_tokens: int = 16000,
    store: RunStore | None = None,  # keep the state of each agent. A run that is run again continues.
    run_id: str | None = None,
) -> str:
    """Run the flow. Return 'done', 'failed' or 'stopped'.

    With a `store`, each agent saves its state after every turn and its tool results in the ledger.
    Run again with the same run id, the agents that ended are skipped and the others continue from
    their last saved turn. This is the recovery of the local engine (the Temporal engine does the
    same, with a server)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    prds = run_dir / "prds"
    prds.mkdir(exist_ok=True)
    if store is not None and run_id is None:
        raise ValueError("a store needs a run id.")

    def run_one(agent: str) -> str:
        def agent_emit(kind: str, data: dict[str, Any]) -> None:
            emit({**data, "agent": agent, "kind": kind, "t": time.time()})  # the fixed fields come last, so data cannot override them

        emit({"agent": agent, "kind": "stage", "status": "running", "t": time.time()})
        if cancel.is_set():
            emit({"agent": agent, "kind": "stage", "status": "skipped", "t": time.time()})
            return "stopped"
        if store is not None and (ended := store.load_result(run_id, agent)) is not None:
            emit({"agent": agent, "kind": "stage", "status": "resumed_done", "t": time.time()})  # it ended in an earlier run
            return stage_status(ended["status"])
        try:
            spec = get_agent(agent)
            message, workspace = agent_job(agent, request, run_dir)
            saved = store.latest_state(run_id, agent) if store is not None else None
            result = loop.run_agent(
                spec, message, workspace, client=client, model=model, compat=compat,
                max_turns=max_turns, max_tokens=max_tokens, cancel=cancel, on_event=agent_emit,
                state=saved[1] if saved and not saved[1].ended else None,
                on_state=(lambda st: store.save_state(run_id, agent, st)) if store is not None else None,
                ledger=store.ledger(run_id, agent) if store is not None else None)
        except Exception as error:  # a broken agent must not break the whole run
            agent_emit("done", {"status": "failed", "error": f"{type(error).__name__}: {error}"[:300], "turns": 0, "files": 0, "usage": {}})
            return "failed"
        if agent in PRD_FILE and result.status == "done":
            save_prd(agent, result, workspace, prds)
            if store is not None:
                store.save_artifact(run_id, PRD_FILE[agent].removesuffix(".md"), prd_text(agent, prds))
        if store is not None and result.status in ("done", "failed", "refused"):  # a final end. The others can continue.
            store.save_result(run_id, agent, result_record(result))
        if result.final_text:
            emit({"agent": agent, "kind": "output", "text": result.final_text[:30000], "t": time.time()})
        return stage_status(result.status)

    stages = [list(s) for s in STAGES] + ([["coder"]] if include_coder else [])
    for stage in stages:
        if len(stage) == 1:
            outcomes = [run_one(stage[0])]
        else:
            with ThreadPoolExecutor(max_workers=len(stage)) as pool:
                outcomes = list(pool.map(run_one, stage))
        if "stopped" in outcomes:
            return "stopped"
        if "failed" in outcomes:
            return "failed"
    return "done"
