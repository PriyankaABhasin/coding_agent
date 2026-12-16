"""The event log of a run: one JSON line per event, in a file in the run store (docs/TEMPORAL_PLAN.md, section 9).

The page used to read events from the memory of the web server, so a restart lost them. Now every
agent (an activity on a worker) appends its events to this file, and the page reads from it. The
page can reconnect and continue from any event number. The number of an event is its line number,
so two writers never need to agree on a counter. Several appends at the same time are safe: each
event is one `write` in append mode.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class EventLog:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def append(self, event: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, default=str, separators=(",", ":")) + "\n"
        with self.path.open("ab") as handle:
            handle.write(line.encode("utf-8"))

    def read(self, after: int = -1) -> list[dict[str, Any]]:
        """The events with a number greater than `after`, each with its number as "i"."""
        try:
            data = self.path.read_bytes()
        except OSError:
            return []
        lines = data.split(b"\n")
        lines.pop()  # what follows the last newline: nothing, or a line that is still being written
        events = []
        for number, line in enumerate(lines):
            if number <= after:
                continue
            try:
                events.append({**json.loads(line), "i": number})
            except ValueError:  # a damaged line: keep the numbering, show nothing
                events.append({"kind": "log_error", "i": number})
        return events

    def count(self) -> int:
        try:
            return self.path.read_bytes().count(b"\n")
        except OSError:
            return 0

    # ---- reading as it grows (the page keeps a position, so it does not read the whole file each time) ----

    def seek_after(self, number: int) -> tuple[int, int]:
        """(byte offset, number of the next event) just after event `number`. -1 gives the start of the file."""
        try:
            data = self.path.read_bytes()
        except OSError:
            return 0, 0
        offset = 0
        for count, line in enumerate(data.split(b"\n")[:-1]):
            if count > number:
                return offset, count
            offset += len(line) + 1
        return offset, max(0, data.count(b"\n"))

    def read_from(self, offset: int, number: int) -> tuple[list[dict[str, Any]], int, int]:
        """The complete events after byte `offset`, the next offset, and the number of the next event."""
        try:
            with self.path.open("rb") as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            return [], offset, number
        end = data.rfind(b"\n") + 1  # a line that is still being written stays for the next call
        events = []
        for line in data[:end].split(b"\n")[:-1]:
            try:
                events.append({**json.loads(line), "i": number})
            except ValueError:
                events.append({"kind": "log_error", "i": number})
            number += 1
        return events, offset + end, number

    def last(self) -> dict[str, Any] | None:
        events = self.read()
        return events[-1] if events else None
