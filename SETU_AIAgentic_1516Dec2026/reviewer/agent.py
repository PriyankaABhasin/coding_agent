"""Chapter 1, Topics 4-7 and 9: the harness. Model, tools and contract in one loop.

For one function: send it, let the model call read-only tools, and parse its final
answer against the output contract. A malformed answer gets exactly one repair
turn (the error message goes back to the model); after that we give up loudly
instead of guessing. The model never changes files: it only gets the read tools.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from reviewer import llm
from reviewer.agent_prompt import parse_answer, system_prompt, user_message
from reviewer.invoke import invoke_json
from reviewer.schemas import ContractError, FunctionInput, FunctionReport
from reviewer.tool_specs import SPECS

# The review agent reads; it does not write or run commands.
READ_ONLY = ["read_file", "find_files", "search_text"]
TOOLS = [SPECS[n].to_openai() for n in READ_ONLY]


class AgentError(RuntimeError):
    """The agent could not produce a valid report (no answer, or the repair failed)."""


@dataclass
class Run:
    report: FunctionReport
    steps: int
    tool_calls: int


def split_functions(path: str, source: str) -> list[FunctionInput]:
    """Every function and method in a file as a FunctionInput, with absolute line numbers.

    Module-level code (outside any function) becomes one pseudo-function "<module>", since
    hardcoded secrets and debug flags live there."""
    tree = ast.parse(source)
    lines = source.splitlines()
    found = [FunctionInput(path, n.name, n.lineno, n.end_lineno, "\n".join(lines[n.lineno - 1:n.end_lineno]))
             for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    inside = {i for f in found for i in range(f.start_line, f.end_line + 1)}
    top = [i for i in range(1, len(lines) + 1) if i not in inside and lines[i - 1].strip()]
    if top:
        found.append(FunctionInput(path, "<module>", top[0], top[-1], "\n".join(lines[top[0] - 1:top[-1]])))
    return sorted(found, key=lambda f: f.start_line)


def review_function(root: Path, fn: FunctionInput, *, chat: Callable = llm.chat, max_steps: int = 6,
                    **chat_options) -> Run:
    """Run the loop for one function. `chat` is replaceable so tests need no network."""
    messages = [{"role": "system", "content": system_prompt()}, {"role": "user", "content": user_message(fn)}]
    calls, repaired = 0, False
    for step in range(1, max_steps + 1):
        reply = chat(messages, tools=TOOLS, max_tokens=1500, **chat_options)
        if reply.tool_calls:
            # Echo the assistant turn, then answer every call it made (each needs its own result).
            messages.append({"role": "assistant", "content": reply.text or None,
                             "tool_calls": list(reply.tool_calls)})
            for call in reply.tool_calls:
                name = call.get("function", {}).get("name", "")
                # Only the read tools were offered; refuse anything else the model invents.
                result = (invoke_json(root, name, call["function"].get("arguments"))
                          if name in READ_ONLY else '{"ok": false, "error": "tool not available"}')
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
                calls += 1
            continue
        try:
            return Run(parse_answer(reply.text, fn), step, calls)
        except ContractError as exc:
            if repaired:
                raise AgentError(f"{fn.name}: answer still invalid after repair: {exc}") from exc
            repaired = True
            messages += [{"role": "assistant", "content": reply.text or ""},
                         {"role": "user", "content": f"Your answer was rejected: {exc}. "
                          "Reply again with only the corrected JSON object."}]
    raise AgentError(f"{fn.name}: no valid answer within {max_steps} steps")


def review_source(root: Path, path: str, source: str, **kw) -> list[FunctionReport]:
    """Review every function of one file. A failed function is reported as an AgentError, not hidden."""
    return [review_function(root, fn, **kw).report for fn in split_functions(path, source)]
