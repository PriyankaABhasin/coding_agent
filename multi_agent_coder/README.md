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

- `find`: locate and understand code through the knowledge graph (`query`, `explain`, `callers`, `callees`, `affected`, `path`, `outline`).
- `read`: line-numbered, paged reads, confined to the workspace (symlink-safe).
- `write`: atomic whole-file write, `overwrite` flag, confined to the workspace.
- `web_search`: Claude (`MAC_SEARCH_MODEL`, default `claude-opus-5-5`) with Anthropic's server-side `web_search_20260318` tool; returns a cited summary plus numbered sources; resumes on `pause_turn`.

## Skills and the frontend agent

Skills are vendored as git submodules in `vendor/`. First checkout needs:

```bash
git clone --recurse-submodules <repo>        # or, in an existing clone:
git submodule update --init --recursive
```

`FrontendAgent` declares `required_skills = ("impeccable",)` ([pbakaus/impeccable](https://github.com/pbakaus/impeccable), Apache 2.0). `Agent.ask` injects the skill into the system prompt on every call, including retries: the SKILL.md, the mandatory `craft-floor` playbook, and the playbook for the chosen command (`FrontendAgent(llm, command="critique")`). If the submodule is missing the agent raises `SkillError` before calling the model. Only those playbooks are inlined (all 45 are ~400 KB); the skill's shell launcher is not available, and the prompt says so.

## Orchestrator prompt and coder agent

- `prompts/orchestrator.md`: prompt only (no code yet). Reads every PRD, classifies differences (agreement, complementary, duplicate, conflict, gap), resolves only by stated rules, escalates the rest, writes `prd/reconciled.md` and `prd/reconciliation-report.md`.
- `agents/coder.py` + `codegen/`: reads PRDs and writes code as an **edit plan**, not whole files. Python edits (`upsert_symbol`, `delete_symbol`, `add_import`) locate code with the AST and splice exact lines, so comments and formatting elsewhere survive. The plan is applied in memory first, every `.py` result is re-parsed, and nothing is written unless all ops succeed; otherwise the exact error goes back to the model. The model is shown an excerpt of the repository knowledge graph (see below) instead of reading files blindly. PRD conflicts are reported in `unresolved` instead of guessed.

## Knowledge graph (graphify)

`codegraph.py` wraps [graphify](https://github.com/Graphify-Labs/graphify) (PyPI `graphifyy`, pinned in `requirements.txt`). It builds a graph of symbols, files, docs and their relations (calls, imports, inherits) from the tree-sitter AST: local, no LLM, no API key. It is a pip dependency rather than a submodule because it is an installable package; we use only its CLI.

- **Runs whenever it is needed:** every graph query first compares a fingerprint of the repo's files (path, size, mtime) with the one stored at the last build and runs `graphify update` if they differ (incremental, ~1 s for small repos). Files written by the `write` tool or the coder are visible to the next query, deletions included. Nothing has to remember to rebuild.
- **Replaces the old find mechanism:** the `find` tool (above) is the agents' way to locate code; the coder agent gets a graph excerpt for its PRDs in place of the former AST outline. AST editing (`codegen/ast_edit.py`) stays: it *changes* code, the graph *finds* it.
- If graphify is not installed the agents raise an error telling you to install it; they do not silently fall back.
- The graph is written to `graphify-out/` in the indexed repo (git-ignored here); `.graphifyignore` excludes `vendor/`.
- Optional: `graphify hook install` also rebuilds on commit, checkout and merge.

## Run-and-test step (`verify/`)

After the backend agent writes code, `run.py` actually runs it, then lets the agent repair what fails (default 2 rounds):

1. create a venv (cached per `requirements.txt` hash) and `pip install` the project's dependencies;
2. import the entrypoint, then boot it with uvicorn on a free port (a throwaway copy, so its database never touches the project);
3. **spec conformance**: every method + path in the architecture spec must exist in the app's `/openapi.json`;
4. **smoke**: send a minimal schema-valid request to every OpenAPI operation; any 5xx or crash fails;
5. run the project's own `tests/` with pytest, if present.

Failures (with server tracebacks) go back to the backend agent via `BackendAgent.repair`, which returns only the files it changes.
Each round's report is written to `out/verification.md`; `run.py` exits non-zero if the final round still fails.
The model declares how to boot the app in the optional `run` field of its output (`entrypoint`, `env`, `headers`).

```bash
python run.py "brief" -o out/ --verify-rounds 3   # more repair attempts
python run.py "brief" -o out/ --no-verify         # skip the step
```

**Security:** verification executes model-written code and installs its dependencies from the network. The server and tests get a
minimal environment (no API keys), but there is **no sandbox**. Run the pipeline in a container or VM you trust, or pass `--no-verify`.
Only Python/ASGI backends are verified for now.

## Models and OpenRouter

`run.py --model <id>` picks the model. An id with a provider prefix goes through OpenRouter (`OPENROUTER_API_KEY`), a bare Claude id goes to Anthropic (`ANTHROPIC_API_KEY`):

```bash
export OPENROUTER_API_KEY=...        # PowerShell: $env:OPENROUTER_API_KEY = "..."
python run.py "A todo app with users and tasks" -o out-deepseek --model deepseek/deepseek-v4-pro
python run.py "A todo app with users and tasks" -o out-glm      --model z-ai/glm-5.3
```

Slugs were checked against OpenRouter's public model list (DeepSeek also lists a newer `deepseek/deepseek-v4-pro-0813`). The `web_search` tool still uses Anthropic's server-side search, so it needs an Anthropic key; the architect and backend agents do not use it.

Options for credit-limited OpenRouter accounts: OpenRouter reserves credit for `max_tokens` up front, so a free-tier account (no purchased credits) gets HTTP 402 (`in_flight_budget_exhausted`) on large requests. Use `--max-tokens N` and `MAC_REASONING_EFFORT=low` (less hidden thinking before the answer). The backend agent writes many files and needs far more than a few thousand tokens, so a real run needs credits added at openrouter.ai/settings/credits.
