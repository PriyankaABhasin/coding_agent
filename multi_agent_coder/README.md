# multi_agent_coder

Multi-agent coding system. Built so far: **Product Architect** and **Backend** agents.
Planned (not built): frontend, data modeling (raw SQL, no ORM), web-fetch docs, refactoring, QA.

Flow: brief -> `ArchitectAgent` -> validated `ArchitectureSpec` (JSON + Markdown) -> `BackendAgent` -> files on disk.

- Agents return strict JSON; invalid output (bad spec, syntax errors, ORM use, unsafe paths) is fed back to the model for up to 3 attempts.
- Backend code must use raw SQL behind repository modules (no ORM).

```bash
pip install anthropic pytest
export ANTHROPIC_API_KEY=...
python run.py "A todo app with users and tasks" -o out/    # add --design-only to stop at the spec
python -m pytest tests                                     # offline, uses a fake LLM
```

## Tools (`tools/`)

Three tools for the upcoming PRD agent, each with a model-facing description and strict JSON schema. No harness yet:
`default_registry(workspace).specs()` gives the schemas for the API, `.execute(name, input)` runs a call and returns a `ToolResult` (errors come back as results, never exceptions).

- `read`: line-numbered, paged reads, confined to the workspace (symlink-safe).
- `write`: atomic whole-file write, `overwrite` flag, confined to the workspace.
- `web_search`: Claude (`MAC_SEARCH_MODEL`, default `claude-opus-5-5`) with Anthropic's server-side `web_search_20260318` tool; returns a cited summary plus numbered sources; resumes on `pause_turn`.
