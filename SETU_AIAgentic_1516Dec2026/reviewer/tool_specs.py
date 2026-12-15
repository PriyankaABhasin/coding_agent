"""Chapter 1, Topics 5 and 7: what the model is told about each tool.

Every tool has four parts, and the model sees all four in its description:
  1. about        what the tool does
  2. when         when it should (and should not) be called
  3. input_schema the arguments, as a JSON Schema
  4. output       the exact shape of the "data" it returns (the output contract)

The model picks tools from these words alone, so a vague description means a
wrong or missing call. The code that runs a tool lives in reviewer/invoke.py.
"""

from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from reviewer import toolset as t


@dataclass(frozen=True)
class ToolSpec:
    name: str
    about: str
    when: str
    input_schema: dict
    output: str
    run: Callable[[Path, dict], Any]  # (root, validated args) -> the "data" value

    def description(self) -> str:
        """The single description string the model reads."""
        return (f"{self.about}\n\nUse when: {self.when}\n\n"
                f"Returns (data): {self.output}\nOn failure: ok=false with an error message.")

    def to_api(self) -> dict:
        """Anthropic-style tool definition."""
        return {"name": self.name, "description": self.description(), "input_schema": self.input_schema}

    def to_openai(self) -> dict:
        """OpenAI/OpenRouter-style tool definition (what llm.chat() talks to)."""
        return {"type": "function", "function": {"name": self.name, "description": self.description(),
                                                 "parameters": self.input_schema}}


def _schema(props: dict, required: list[str]) -> dict:
    # additionalProperties False: an argument we did not name is an error, never silently ignored.
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


PATH = {"type": "string", "description": "Path relative to the workspace root, e.g. app.py"}

SPECS: dict[str, ToolSpec] = {s.name: s for s in [
    ToolSpec(
        "read_file",
        about="Read a text file, or a range of its lines. Every line comes back prefixed with its line number.",
        when="You need to see code before judging it, or to get the exact line numbers a finding must cite. "
             "Prefer a narrow start/end range over reading a whole large file.",
        input_schema=_schema({"path": PATH,
                              "start": {"type": "integer", "description": "First line, 1-based (default 1)"},
                              "end": {"type": "integer", "description": "Last line, inclusive (default: end of file)"}},
                             ["path"]),
        output='{"text": "<lines as \'N: code\', joined by newlines; truncated past 6000 characters>"}',
        run=lambda root, a: {"text": t.read_file(root, a["path"], a.get("start", 1), a.get("end"))}),
    ToolSpec(
        "write_file",
        about="Create a file, or overwrite it completely with new content.",
        when="You are making a new file, or replacing a whole file. To change part of an existing file use "
             "edit_file instead, so the rest is not lost.",
        input_schema=_schema({"path": PATH, "content": {"type": "string", "description": "The full new file text"}},
                             ["path", "content"]),
        output='{"message": "wrote N characters to <path>"}',
        run=lambda root, a: {"message": t.write_file(root, a["path"], a["content"])}),
    ToolSpec(
        "edit_file",
        about="Replace one piece of text in an existing file with another.",
        when="You are fixing or changing part of a file. `old` must match the file exactly and occur once: "
             "include enough surrounding lines to make it unique. Read the file first.",
        input_schema=_schema({"path": PATH, "old": {"type": "string", "description": "Exact text to replace"},
                              "new": {"type": "string", "description": "Replacement text"}},
                             ["path", "old", "new"]),
        output='{"message": "edited <path>"}',
        run=lambda root, a: {"message": t.edit_file(root, a["path"], a["old"], a["new"])}),
    ToolSpec(
        "find_files",
        about="List files whose name matches a glob pattern.",
        when="You do not know where something lives, or want every file of a kind (for example *.py). "
             "To look inside files, use search_text instead.",
        input_schema=_schema({"pattern": {"type": "string", "description": 'Glob on the file name, e.g. "*.py"'}}, []),
        output='{"files": ["<relative path>", ...]}  (at most 200)',
        run=lambda root, a: {"files": t.find_files(root, a.get("pattern", "*"))}),
    ToolSpec(
        "search_text",
        about="Search file contents for text or a regular expression.",
        when="You are hunting for a risky pattern (for example os.system, execute(, password =) or for every "
             "use of a function, before reading whole files.",
        input_schema=_schema({"query": {"type": "string", "description": "Text to find"},
                              "glob": {"type": "string", "description": 'Only files matching this, e.g. "*.py"'},
                              "regex": {"type": "boolean", "description": "Treat query as a regex (default false)"}},
                             ["query"]),
        output='{"matches": [{"path": str, "line": int, "text": str}, ...]}  (at most 50)',
        run=lambda root, a: {"matches": [asdict(m) for m in
                                         t.search_text(root, a["query"], a.get("glob", "*"), a.get("regex", False))]}),
    ToolSpec(
        "run_command",
        about="Run an allow-listed program (python, pytest, semgrep, bandit, git, ruff) in the workspace. "
              "No shell: pass the program and its arguments as separate items.",
        when="You need a real tool's verdict: a scanner, the tests, or git history. Do not use it to read "
             "or search files; the file tools are cheaper and safer.",
        input_schema=_schema({"argv": {"type": "array", "items": {"type": "string"},
                                       "description": 'Program then arguments, e.g. ["bandit", "-r", "."]'},
                              "timeout": {"type": "number", "description": "Seconds before giving up (default 30)"}},
                             ["argv"]),
        output='{"returncode": int, "output": "<stdout then stderr, truncated past 6000 characters>"}',
        run=lambda root, a: asdict(t.run_command(root, a["argv"], a.get("timeout", 30.0)))),
]}
