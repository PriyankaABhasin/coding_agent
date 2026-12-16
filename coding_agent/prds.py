"""Load PRD files into the first message of an agent run."""

from __future__ import annotations

from pathlib import Path

MAX_TOTAL_CHARS = 600_000


class PrdError(Exception):
    pass


def find_prd_files(inputs: list[str | Path]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        path = Path(item).expanduser()
        if path.is_dir():
            files += sorted(p for p in path.rglob("*.md") if p.is_file())
        elif path.is_file():
            files.append(path)
        else:
            raise PrdError(f"PRD path not found: {item}")
    if not files:
        raise PrdError("no PRD files (.md) found.")
    seen: set[Path] = set()
    unique = []
    for file in files:
        resolved = file.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(file)
    return unique


def load_prds(inputs: list[str | Path]) -> str:
    """Return the PRDs as one text block. The Reconciliation PRD is placed first."""
    files = find_prd_files(inputs)
    files.sort(key=lambda p: (0 if "reconcil" in p.name.lower() else 1, str(p)))
    blocks: list[str] = []
    total = 0
    for file in files:
        text = file.read_text(encoding="utf-8")
        total += len(text)
        if total > MAX_TOTAL_CHARS:
            raise PrdError(
                f"the PRDs are larger than {MAX_TOTAL_CHARS} characters. "
                "Run the Orchestrator Agent first and pass only its Reconciliation PRD and the PRDs that it points to."
            )
        blocks.append(f'<prd file="{file.name}">\n{text.rstrip()}\n</prd>')
    return "\n\n".join(blocks)


def build_user_message(task: str, prd_inputs: list[str | Path]) -> str:
    parts = [task.strip()]
    if prd_inputs:
        parts.append("The PRDs follow. Read all of them before you act.\n\n" + load_prds(prd_inputs))
    return "\n\n".join(p for p in parts if p)


CODER_TASK = (
    "Build the system that the PRDs below describe. "
    "Write the code, the SQL migrations, and the tests in the workspace with your tools. "
    "Finish with the build report."
)
