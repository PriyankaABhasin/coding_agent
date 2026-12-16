# Prompt Log

Every prompt given in this project, recorded verbatim, in order, with what it produced. Updated and committed after each prompt.

## 1. Project kickoff and first two agent prompts

**Prompt:**

> in this project we will build a multi agent coding system.
>
> it will have the following agents:
>
> 1. frontend agent -- UI and UX
> 2. backend agent
> 3. Data Modelling Agent -- schemas and the SQL code ( do not use an ORM)
> 4. web fetching agent for reading updated  documentation for APIs
> 5. product architect + product designer  agent
> 6. refactoring agent
> 7. q/a / test generation agent
>
> build the backend and product architect+designer agent
>
> just build me the prompts for these agents and nothing else

**Produced:**
- `prompts/backend_agent.md`
- `prompts/product_architect_designer_agent.md`

## 2. Logging and commit workflow

**Prompt:**

> for every prompt that we write, note that to a file, note every decision to another file and commit and push after every prompt.

**Produced:**
- `PROMPT_LOG.md` (this file)
- `DECISIONS.md`
- `.gitignore` (keeps `.env` out of git)
- First commit, pushed to `origin/main`

## 3. PRD-only output and ASD-STE100 writing

**Prompt:**

> one change -- we dont want the agents to write the code -- we want them to output just very well defined Prds.
>
> for the prompts, please follow asd-ste100 writing scheme.

**Produced:**
- `prompts/backend_agent.md` rewritten: the agent now writes a Backend PRD only.
- `prompts/product_architect_designer_agent.md` rewritten: the agent now writes a Product PRD only.
- Both prompts are written in ASD-STE100 Simplified Technical English.
- `PROMPT_LOG.md` and `DECISIONS.md` updated.

## 4. All seven agents output PRDs only; flesh out the rest

**Prompt:**

> yes all seven do, flesh it out.

**Produced:**
- `prompts/frontend_agent.md` (Frontend PRD)
- `prompts/data_modelling_agent.md` (Data PRD)
- `prompts/web_fetching_agent.md` (Integration PRD)
- `prompts/refactoring_agent.md` (Refactoring PRD)
- `prompts/qa_test_agent.md` (Test PRD)
- All seven prompts now exist, all PRD-only, all in ASD-STE100 style.

## 5. Build the tools: read, write, web_search

**Prompt:**

> we take user input and build PRDs out of it.
>
>
> 1. lets build out tools -- read, write, web_search
>
>
> just build the tools -- and their descriptions and use an appropriate llm for web search
>
>
> do not the build the harness yet.

**Produced:**
- `coding_agent/tools/` package: `read.py`, `write.py`, `web_search.py`, `paths.py`, `definitions.py`, `__init__.py`
- `tests/` (17 tests pass, 1 live test skipped), `pyproject.toml`, `.gitignore` additions
- No harness (no agent loop, no prompt loading, no PRD pipeline).

## 6. Connect impeccable to the frontend agent (git submodule)

**Prompt:**

> also connect impeccable with the frontend agent so that it gets access to its skills. make sure it gets invoked every time the frontend agent runs:  https://github.com/pbakaus/impeccable.
>
>
> implement it as a git submodule.

**Produced:**
- `vendor/impeccable` git submodule (shallow, pinned commit), `.gitmodules`
- `coding_agent/skills.py`: loads the skill, fails closed if it is missing
- `coding_agent/agents.py`: `get_agent("frontend")` always adds the skill and its tool
- `prompts/frontend_agent.md` updated to require the skill
- `tests/test_skills.py`

## 7. Orchestrator prompt and the agent loop

**Prompt:**

> 1. lets also build out an orchestrator agent -- that reads all the PRDs and reconciles all of the differences -- just the prompt.
>
>
>
> 2. now, lets build the agent loop -- something that reads the PRDs and writes the actual code -- build it using an AST where necessary

**Produced:**
- `prompts/orchestrator_agent.md` (Reconciliation PRD)
- `prompts/coder_agent.md` (the agent that writes code from PRDs)
- `coding_agent/loop.py`, `agents.py`, `prds.py`, `cli.py`, `__main__.py`
- `coding_agent/ast_tools/` and `coding_agent/tools/ast_tools.py`: AST-based code tools
- `tests/test_ast_tools.py`, `tests/test_loop.py` (53 tests pass, 1 live test skipped)

## 8. Replace impeccable with getdesign.md

**Prompt:**

> remove impeccable, get getdesign md instead. its also aviailable as a github repo so lets use that.

**Produced:**
- impeccable submodule and `coding_agent/skills.py` removed
- `vendor/awesome-design-md` submodule (VoltAgent/awesome-design-md, the source of getdesign.md)
- `coding_agent/design_library.py`, updated `agents.py`, `loop.py`, `prompts/frontend_agent.md`
- `tests/test_design_library.py` replaces `tests/test_skills.py`

## 9. Confirm the design library repo

**Prompt:**

> Yes, keep it

**Produced:**
- No code change. Confirms `VoltAgent/awesome-design-md` as the getdesign.md repo.

## 10. Knowledge graph with graphify

**Prompt:**

> lets also build a knowledge graph using graphify and replace /build it the existing find tool that we use with it.
>
> https://github.com/Graphify-Labs/graphify
>
> also make sure that it runs whenever it is requested.

**Produced:**
- `coding_agent/tools/graph.py` with the tools `graph_build`, `graph_find`, `graph_ask`
- `find_usages` removed (tool, definition, test, prompt text)
- graphify added as a pinned dependency in `pyproject.toml`
- `--build-graph` option in the CLI; `graphify-out/` in `.gitignore`
- `tests/test_graph.py`; updated `agents.py`, `prompts/coder_agent.md`, `definitions.py`

## 11. Graph tools for all agents

**Prompt:**

> give its access to all the agents

**Produced:**
- `agents.py`: every agent now gets `graph_build`, `graph_find`, `graph_ask` and the knowledge-graph prompt section
- `tests/test_graph.py`: test for all 9 agents

## 12. Live graph with graphify watch

**Prompt:**

> yes do it live using graphify watch. spin up an instance locally.

**Produced:**
- Live watcher in `coding_agent/tools/graph.py` (`graphify.watch` as a local process)
- `python -m coding_agent --watch-graph --workspace DIR`
- `watchdog` dependency; `tests/conftest.py`; 6 new tests in `tests/test_graph.py`
- A watcher started on this project (pid in the reply)

## 13. Run the agent loop live

**Prompt:**

> run the agent loop live on a small task

**Produced:**
- No live run: this computer has no Anthropic credentials (no `ANTHROPIC_API_KEY`, no `ant` login).
- `examples/slugify_prd.md`, a small PRD for the first live run.

## 14. Run the agent loop live on OpenRouter

**Prompt:**

> we have openrouter creds. run it using that. use deepseek v4 pro. use glm 5.3

**Produced:**
- `coding_agent/providers.py`, `--provider openrouter`, `--env-file`, `--max-tokens` in the CLI, `compat` mode in the loop
- Two live runs of the coder on `examples/slugify_prd.md`: `deepseek/deepseek-v4-pro` and `z-ai/glm-5.3`
- Build reports in `examples/live_runs/`; `tests/test_providers.py`, one new loop test

## 15. Live web page for the agents (and a pause on the OpenRouter runs)

**Prompt:**

> Actually, no, let's not do that. Instead, let's actually build a one-paged website where we show live every agent that is getting triggered, and at the same time, let's say if the front end agent invokes a tool, okay, for example, we also show exactly what tool is getting invoked and what is like the plan act observe loop. So I want to demonstrate that. So it should be live. It can have a small interface like ChatGPT or Claude, whatever.

**Produced:**
- `coding_agent/web.py` (server, server-sent events), `coding_agent/web_static/index.html` (the page), `coding_agent/pipeline.py` (the whole flow)
- Loop events `plan`, `think`, `act`, `observe`, `delta`; `cancel` option for `run_agent`

## 16. Architecture conventions

**Prompt:**

> For all of the files that our app creates, let's follow these set of conventions so that all of the apps that we create out of it come out with one proper architecture.
>
> for tasks, use celery+redis
>
> (pasted: the backend module responsibility table, and the frontend tool table with its rules)
>
> lets put these conventions into a file called architecture.md file.

**Produced:**
- `architecture.md` (the pasted conventions, plus a section "Background tasks: Celery with Redis")
- `agents.py`: the text is added to the coder, backend, frontend, data modelling, orchestrator, QA and refactoring agents; `tests/test_architecture.py`

## 17. Plan for Temporal (no implementation)

**Prompt:**

> agent's case. Oh, sorry, let me. Just, so we ran this and it worked, but one of the problems we faced was the agents crashed when we ran out of balance. What we want to do is use temporal so as to save the state of every agent before crashes so that we can recover from whatever stage we are crashing. But please do not proceed with implementing temporal just yet because this is a multi-agent system. I need you to build a plan and tell me how these different agents need to be implemented first.

**Produced:**
- `docs/TEMPORAL_PLAN.md` (plan only; no code changed)

## 18. Phase 1 of the Temporal plan: a saved state and a resume

**Prompt:**

> i was wrong, the temporal plan yiou have created temporal.md now proceed

**Produced:**
- `coding_agent/loop.py`: the loop is split into steps with one serialisable `AgentState` (phase 1 of `docs/TEMPORAL_PLAN.md`); `run_agent` can continue from a saved state
- `coding_agent/cli.py`: `--state-file` and `--resume`
- `tests/test_state.py`


## 19. Install Temporal and continue

**Prompt:**

> Install and continue

**Produced:**
- Temporal CLI 1.10.2 (the development server; in this build session it was taken out of the `temporalio/temporal` image, because the usual download is blocked), `temporalio` 1.38.0 in `pyproject.toml`
- `coding_agent/durable/` (`hello.py`: a hello-world workflow), `tests/test_durable.py`; `tests/conftest.py` starts a real `temporal server start-dev` once per test session (skipped if the CLI is not found)
- `coding_agent/store.py` (run store, tool ledger, artifacts), `coding_agent/errors.py` (typed model errors), the steps and the ledger in `loop.py`, the ledger in the CLI, the store in the pipeline
- `tests/test_store.py`

## 20. Phase 3 of the Temporal plan

**Prompt:**

> Start phase 3

**Produced:**
- `coding_agent/durable/activities.py` (the activities, their options and retry policies, `make_worker`), `coding_agent/durable/events.py` (event log)
- `tests/test_activities.py` (each activity alone); a server test in `tests/test_durable.py`

## 21. Phase 4 of the Temporal plan

**Prompt:**

> Start phase 4

**Produced:**
- `coding_agent/durable/workflows.py` (`AgentWorkflow`)
- `tests/test_workflows.py`, `tests/data/agent_workflow_history.json` (a saved history for the replay test)

## 22. Phase 5 of the Temporal plan

**Prompt:**

> Start phase 5

**Produced:**
- `RunWorkflow` in `coding_agent/durable/workflows.py`; activities `reopen_agent` and `collect_prd`
- `tests/test_run_workflow.py`

## 23. Phase 6 of the Temporal plan

**Prompt:**

> Start phase 6

**Produced:**
- `coding_agent/worker.py` (the Temporal worker)
- `coding_agent/web.py`: `--engine temporal` (default) and `--engine local`; the page reads the event log file; recovery of running runs after a restart; `/api/resume`, `/api/retry`, `/api/skip`
- `coding_agent/web_static/index.html`: Paused banner with Resume, Failed with Retry / Skip, engine label, re-attach to an active run
- `tests/test_web.py` (both engines), `tests/test_worker.py` (a worker process killed with SIGKILL in the middle of a run; a second worker finishes it)
- Checked by hand in Chromium: pause, reload of the page, Resume, Retry. *Not done: a live run on OpenRouter (no key in the build session).*

## 24. Block `.GIT` and `.ENV` in any case

**Prompt:**

> (From the reference log that the user pasted: "Fix the case bypass" after a security scan.) I found it by reading `tools/paths.py`, not by running the scanner.

**Produced:**
- `coding_agent/tools/paths.py`: `is_blocked` compares `.git` and `.env` names without regard to case (`casefold`)
- `tests/test_file_tools.py`: `test_blocked_names_ignore_case` (6 paths; 5 of them failed before the fix, and `.env.EXAMPLE` is still allowed)
