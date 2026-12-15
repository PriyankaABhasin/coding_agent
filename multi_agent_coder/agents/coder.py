"""Coder agent: reads PRDs and writes the actual code.

The model returns an edit plan, not whole files. Edits to Python go through the AST
(codegen/ast_edit.py), so existing code, comments and formatting outside the edited
symbol are untouched. The plan is applied in memory first; nothing is written to disk
unless every op succeeds and every .py file still parses, otherwise the exact error is
fed back to the model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from base import Agent
from codegen.ast_edit import EditError
from codegen.ops import Tree, apply_ops

MAX_PRD_CHARS = 300_000

SYSTEM = """You are a senior software engineer. Implement the product requirements in the PRDs you are given
by editing the repository. You are shown the PRDs and an outline (signatures and line ranges) of the existing Python code.

Rules:
- Build exactly what the PRDs require. Trace each piece of code to a requirement; do not add features.
- If PRDs contradict each other or leave a blocking gap, do NOT guess: implement only the uncontested parts and list each
  problem in "unresolved" (one sentence each, naming the PRD files).
- Change existing code with the smallest edit. Prefer upsert_symbol (one function, class or method) over rewriting a file;
  use write_file only for new files, non-Python files, or when most of a file changes.
- Match the style and structure of the existing code. Add imports with add_import, not inside symbol code.
- Validate input, use parameterised SQL (no ORM unless the repo already uses one), never hard-code secrets.
- You may reference only symbols that exist in the outline or that your own ops create.
- Do not write tests unless a PRD requires them.

Reply with ONE JSON object only:
{"ops": [ {"op": "write_file", "path": "...", "content": "..."},
          {"op": "upsert_symbol", "path": "x.py", "symbol": "func" | "Class" | "Class.method", "code": "def func(): ..."},
          {"op": "delete_symbol", "path": "x.py", "symbol": "..."},
          {"op": "add_import", "path": "x.py", "statement": "from a import b"} ],
 "notes": ["short implementation notes"], "unresolved": ["PRD problems you did not guess at"]}
Paths are relative to the repository root. `code` for upsert_symbol is exactly one definition."""


@dataclass
class CodeResult:
    files: list[str]
    notes: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)


def read_prds(prd_dir: str | Path) -> str:
    d = Path(prd_dir)
    files = sorted(d.rglob("*.md")) if d.is_dir() else []
    if not files:
        raise FileNotFoundError(f"no PRD (.md) files found in {prd_dir}")
    text = "\n\n".join(f"=== PRD: {f.relative_to(d).as_posix()} ===\n{f.read_text(encoding='utf-8')}" for f in files)
    if len(text) > MAX_PRD_CHARS:
        raise ValueError(f"PRDs total {len(text)} characters (max {MAX_PRD_CHARS}); reconcile them into one PRD first")
    return text


class CoderAgent(Agent):
    name = "coder"
    system_prompt = SYSTEM

    def __init__(self, llm):
        super().__init__(llm)
        self._tree: Tree | None = None

    def parse(self, data: dict) -> CodeResult:
        # Fresh overlay each attempt so a failed attempt leaves no partial state behind.
        self._tree.changed = {}
        for key in ("notes", "unresolved"):
            if not isinstance(data.get(key, []), list):
                raise ValueError(f"'{key}' must be a list of strings")
        try:
            changed = apply_ops(self._tree, data.get("ops", []))
        except EditError as e:
            raise ValueError(str(e))
        if not changed and not data.get("unresolved"):
            raise ValueError("the plan changes nothing; either implement the PRDs or list why in 'unresolved'")
        return CodeResult(sorted(changed), list(data.get("notes", [])), list(data.get("unresolved", [])))

    def implement(self, prd_dir: str | Path, repo_dir: str | Path) -> CodeResult:
        self._tree = Tree(repo_dir)
        result = self.ask(f"{read_prds(prd_dir)}\n\n=== Existing code outline ===\n{self._tree.outline()}")
        for rel, content in self._tree.changed.items():  # reached only if every op applied
            target = (self._tree.root / rel).resolve()
            if self._tree.root not in target.parents:
                raise ValueError(f"unsafe path '{rel}'")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return result
