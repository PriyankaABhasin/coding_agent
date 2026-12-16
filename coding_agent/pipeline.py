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
) -> str:
    """Run the flow. Return 'done', 'failed' or 'stopped'."""
    run_dir.mkdir(parents=True, exist_ok=True)
    prds = run_dir / "prds"
    prds.mkdir(exist_ok=True)

    def run_one(agent: str) -> str:
        def agent_emit(kind: str, data: dict[str, Any]) -> None:
            emit({**data, "agent": agent, "kind": kind, "t": time.time()})  # the fixed fields come last, so data cannot override them

        emit({"agent": agent, "kind": "stage", "status": "running", "t": time.time()})
        if cancel.is_set():
            emit({"agent": agent, "kind": "stage", "status": "skipped", "t": time.time()})
            return "stopped"
        try:
            spec = get_agent(agent)
            if agent == "coder":
                message = build_user_message(CODER_TASK, [prds])
                workspace = run_dir / "app"
            else:
                task = TASKS[agent].format(request=request.strip()) + NO_QUESTIONS
                message = build_user_message(task, [prds] if any(prds.rglob("*.md")) else [])
                workspace = run_dir / "work" / agent
            result = loop.run_agent(spec, message, workspace, client=client, model=model, compat=compat,
                                    max_turns=max_turns, max_tokens=max_tokens, cancel=cancel, on_event=agent_emit)
        except Exception as error:  # a broken agent must not break the whole run
            agent_emit("done", {"status": "failed", "error": f"{type(error).__name__}: {error}"[:300], "turns": 0, "files": 0, "usage": {}})
            return "failed"
        if agent in PRD_FILE and result.status == "done":
            save_prd(agent, result, workspace, prds)
        if result.final_text:
            emit({"agent": agent, "kind": "output", "text": result.final_text[:30000], "t": time.time()})
        return "done" if result.status == "done" else ("stopped" if result.status == "stopped" else "failed")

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
