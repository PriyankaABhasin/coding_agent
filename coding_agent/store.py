"""The run store: where a run keeps what must survive a crash (docs/TEMPORAL_PLAN.md, section 5).

One directory per run. The first version is a directory on one machine; the names are keys, so an
object store can take its place later.

    <root>/<run_id>/
        states/<agent>/000001.json    the saved state of an agent. A new file for each save, never changed.
        ledger/<agent>/<hash>.json    the result of each tool call, by call id
        artifacts/<name>/v1.md        the PRDs, one new version for each save
        results/<agent>.json          how an agent ended
        events.jsonl                  the event log (durable/events.py)
        work/<agent>/, app/           the workspaces (not keys: real directories the tools write in)

Temporal keeps only a `Pointer` (key and hash) to a state, not the state. A state can be several MB
and a workflow payload is limited to about 2 MB (the "claim check" pattern).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .loop import AgentState, StateError

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CODER = "coder"


class StoreError(ValueError):
    """A bad name, a missing key, or a stored file that does not match its pointer."""


@dataclass(frozen=True)
class Pointer:
    """Where a stored file is, and what it must contain. Small, so it can live in a workflow history."""
    key: str  # path below the run store, for example "<run_id>/states/backend/000003.json"
    sha256: str


def _name(value: str, what: str) -> str:
    if not isinstance(value, str) or not _NAME.match(value):
        raise StoreError(f"bad {what}: {value!r}. Use letters, digits, '-' and '_' only.")
    return value


def _write_new(target: Path, data: bytes) -> bool:
    """Write `data` to `target` as a complete file, or not at all. False if `target` already exists.
    Nothing ever overwrites a file, so a retry cannot damage a good state."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_bytes(data)
    try:
        os.link(temporary, target)  # fails if the target exists
        return True
    except FileExistsError:
        return False
    finally:
        temporary.unlink(missing_ok=True)


class Ledger:
    """The result of each tool call of one agent, by call id. The first result for an id is kept."""

    def __init__(self, directory: Path):
        self.directory = directory

    def _file(self, call_id: str) -> Path:
        return self.directory / (hashlib.sha256(str(call_id).encode()).hexdigest()[:40] + ".json")

    def get(self, call_id: str) -> dict[str, Any] | None:
        try:
            record = json.loads(self._file(call_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return record if record.get("id") == call_id else None

    def put(self, call_id: str, record: dict[str, Any]) -> None:
        _write_new(self._file(call_id), json.dumps({"id": call_id, **record}).encode())


class RunStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    # ---- paths ----
    def run_dir(self, run_id: str) -> Path:
        return self.root / _name(run_id, "run id")

    def workspace(self, run_id: str, agent: str) -> Path:
        return self.run_dir(run_id) / ("app" if _name(agent, "agent") == CODER else f"work/{agent}")

    def prds_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "prds"

    def events_file(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "events.jsonl"

    def runs(self) -> list[str]:
        """The ids of the runs in the store, oldest first."""
        if not self.root.is_dir():
            return []
        found = [d for d in self.root.iterdir() if d.is_dir() and (d / "request.json").is_file()]
        return [d.name for d in sorted(found, key=lambda d: d.stat().st_mtime)]

    # ---- the request of a run ----
    def save_request(self, run_id: str, data: dict[str, Any]) -> None:
        _write_new(self.run_dir(run_id) / "request.json", json.dumps(data).encode())

    def load_request(self, run_id: str) -> dict[str, Any] | None:
        try:
            return json.loads((self.run_dir(run_id) / "request.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # ---- states ----
    def _put(self, directory: Path, name_format: str, data: bytes) -> Pointer:
        """Write `data` to the next free name in `directory`. `name_format` has one {} for the number."""
        directory.mkdir(parents=True, exist_ok=True)
        number = len(list(directory.glob("*"))) + 1
        while not _write_new(directory / name_format.format(number), data):
            number += 1  # another writer took this name (for example, an attempt that timed out)
        target = directory / name_format.format(number)
        return Pointer(target.relative_to(self.root).as_posix(), hashlib.sha256(data).hexdigest())

    def save_state(self, run_id: str, agent: str, state: AgentState) -> Pointer:
        directory = self.run_dir(run_id) / "states" / _name(agent, "agent")
        return self._put(directory, "{:06d}.json", json.dumps(state.to_dict(), default=str).encode())

    def read(self, pointer: Pointer) -> bytes:
        target = (self.root / pointer.key).resolve()
        if not target.is_relative_to(self.root):
            raise StoreError("the pointer leaves the run store.")
        try:
            data = target.read_bytes()
        except OSError as error:
            raise StoreError(f"cannot read {pointer.key}: {error.strerror or error}") from error
        if hashlib.sha256(data).hexdigest() != pointer.sha256:
            raise StoreError(f"{pointer.key} does not match its pointer (it was changed).")
        return data

    def load_state(self, pointer: Pointer) -> AgentState:
        try:
            return AgentState.from_dict(json.loads(self.read(pointer)))
        except ValueError as error:
            if isinstance(error, StateError):
                raise
            raise StoreError(f"{pointer.key} is not a saved state: {error}") from error

    def latest_state(self, run_id: str, agent: str) -> tuple[Pointer, AgentState] | None:
        directory = self.run_dir(run_id) / "states" / _name(agent, "agent")
        for target in sorted(directory.glob("*.json"), reverse=True):  # newest first. A damaged file is skipped.
            data = target.read_bytes()
            pointer = Pointer(target.relative_to(self.root).as_posix(), hashlib.sha256(data).hexdigest())
            try:
                return pointer, AgentState.from_dict(json.loads(data))
            except ValueError:
                continue
        return None

    # ---- the ledger ----
    def ledger(self, run_id: str, agent: str) -> Ledger:
        return Ledger(self.run_dir(run_id) / "ledger" / _name(agent, "agent"))

    # ---- artifacts: the PRDs. Each save is a new version. ----
    def save_artifact(self, run_id: str, name: str, text: str) -> Pointer:
        directory = self.run_dir(run_id) / "artifacts" / _name(name, "artifact name")
        return self._put(directory, "v{}.md", text.encode("utf-8"))

    def latest_artifact(self, run_id: str, name: str) -> str | None:
        files = sorted((self.run_dir(run_id) / "artifacts" / _name(name, "artifact name")).glob("v*.md"),
                       key=lambda f: int(f.stem[1:]))
        return files[-1].read_text(encoding="utf-8") if files else None

    # ---- how an agent ended ----
    def save_result(self, run_id: str, agent: str, result: dict[str, Any]) -> None:
        """Written once. The first result of an agent stays, so a late retry cannot change it."""
        _write_new(self.run_dir(run_id) / "results" / f"{_name(agent, 'agent')}.json", json.dumps(result).encode())

    def load_result(self, run_id: str, agent: str) -> dict[str, Any] | None:
        try:
            return json.loads((self.run_dir(run_id) / "results" / f"{_name(agent, 'agent')}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def clear_result(self, run_id: str, agent: str) -> None:
        """Forget how an agent ended (a person chose to retry it)."""
        (self.run_dir(run_id) / "results" / f"{_name(agent, 'agent')}.json").unlink(missing_ok=True)


def pointer_dict(pointer: Pointer) -> dict[str, str]:
    return asdict(pointer)
