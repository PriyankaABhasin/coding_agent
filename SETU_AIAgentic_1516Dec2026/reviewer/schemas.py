"""Chapter 1, Topic 9: the input and output contracts for function-level bug detection.

Input  (what we send the model): one function, where it lives, its line range, as JSON.
Output (what the model must answer): the kinds of vulnerability found and the lines.

Both are plain dataclasses with from_json/to_json. from_json checks the shape and
raises ContractError naming the bad field, so a malformed model answer is caught
here instead of deep in the pipeline.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

# A closed list: a free-text "kind" cannot be counted, compared or scored.
VULN_KINDS = (
    "sql_injection", "command_injection", "path_traversal", "xss", "ssrf",
    "hardcoded_secret", "insecure_deserialization", "weak_crypto",
    "broken_auth", "missing_authorization", "sensitive_data_exposure", "other",
)


class ContractError(ValueError):
    """A JSON block does not match the contract. The message names the field."""


def _need(data: Any, key: str, kind: type, where: str) -> Any:
    """data[key], required and of type `kind` (bool is not an int here)."""
    if not isinstance(data, dict):
        raise ContractError(f"{where}: expected a JSON object")
    value = data.get(key)
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ContractError(f"{where}.{key}: expected {kind.__name__}")
    return value


def _line(value: Any, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ContractError(f"{where}: line numbers are integers >= 1")
    return value


@dataclass
class FunctionInput:
    """One function to review. Lines are 1-based, as the file shows them."""

    file: str
    name: str
    start_line: int
    end_line: int
    code: str  # the function's source, so the model need not fetch the file

    def __post_init__(self) -> None:
        _line(self.start_line, "start_line")
        if _line(self.end_line, "end_line") < self.start_line:
            raise ContractError("end_line: must not be before start_line")

    @classmethod
    def from_json(cls, text: str | dict) -> "FunctionInput":
        data = json.loads(text) if isinstance(text, str) else text
        return cls(file=_need(data, "file", str, "input"), name=_need(data, "name", str, "input"),
                   start_line=_need(data, "start_line", int, "input"),
                   end_line=_need(data, "end_line", int, "input"), code=_need(data, "code", str, "input"))

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


@dataclass
class Vulnerability:
    """One kind of vulnerability and every line it touches."""

    kind: str
    lines: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in VULN_KINDS:
            raise ContractError(f"kind: {self.kind!r} is not one of {', '.join(VULN_KINDS)}")
        if not self.lines:
            raise ContractError("lines: a finding needs at least one line")
        for n in self.lines:
            _line(n, "lines")


@dataclass
class FunctionReport:
    """The answer for one function. An empty `vulnerabilities` means none found."""

    file: str
    name: str
    vulnerabilities: list[Vulnerability] = field(default_factory=list)

    @classmethod
    def from_json(cls, text: str | dict, source: FunctionInput | None = None) -> "FunctionReport":
        """Parse a model answer. With `source`, also require every line to lie inside that function."""
        data = json.loads(text) if isinstance(text, str) else text
        items = _need(data, "vulnerabilities", list, "output")
        vulns = []
        for i, item in enumerate(items):
            lines = _need(item, "lines", list, f"vulnerabilities[{i}]")
            vulns.append(Vulnerability(_need(item, "kind", str, f"vulnerabilities[{i}]"), lines))
        report = cls(_need(data, "file", str, "output"), _need(data, "name", str, "output"), vulns)
        if source:
            report.check_against(source)
        return report

    def check_against(self, source: FunctionInput) -> None:
        """A line outside the function means the model invented or misread it."""
        if (self.file, self.name) != (source.file, source.name):
            raise ContractError(f"output answers {self.file}:{self.name}, not {source.file}:{source.name}")
        for v in self.vulnerabilities:
            for n in v.lines:
                if not source.start_line <= n <= source.end_line:
                    raise ContractError(
                        f"lines: {n} is outside {source.name} ({source.start_line}-{source.end_line})")

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


# What the prompt shows the model, so it knows the exact shape to answer with.
EXAMPLE_INPUT = FunctionInput("app.py", "get_user", 10, 12,
                              'def get_user(uid):\n    q = "SELECT * FROM users WHERE id=" + uid\n'
                              "    return db.execute(q)\n")
EXAMPLE_OUTPUT = FunctionReport("app.py", "get_user", [Vulnerability("sql_injection", [11, 12])])
