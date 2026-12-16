# Decisions

Every decision made in this project, in order, with the reason. Updated and committed after each prompt.

## Prompt 1 — Project kickoff and first two agent prompts

- **D1. The system has seven agents:** frontend, backend, data modelling, web fetching, product architect + designer, refactoring, QA/test generation. *Source: user.*
- **D2. No ORM anywhere.** The data modelling agent owns schemas and SQL; other agents use plain drivers and explicit SQL. *Source: user.*
- **D3. Only the backend and product architect + designer prompts are built now,** and nothing else (no code, no scaffolding). *Source: user.*
- **D4. Agent prompts are stored as markdown files in `prompts/`,** one file per agent. *Why: easy to version, diff and load into an agent runtime later.*
- **D5. Product architect is upstream of all agents and its spec is the source of truth.** It writes specs, not code. *Why: contract-first handoffs stop the specialists from guessing.*
- **D6. The backend agent never authors schemas or migrations.** It requests them from the data modelling agent and writes only application queries. *Why: keeps one owner for the data layer.*
- **D7. Third-party APIs are never used from memory.** Both agents route verification through the web fetching agent. *Why: API docs go stale.*
- **D8. Both prompts require a fixed handoff format** so agents can pass work to each other predictably.
- **D9. The architect asks at most 5 questions, in one batch, each with a default.** *Why: avoids stalling on back-and-forth.*

## Prompt 2 — Logging and commit workflow

- **D10. `PROMPT_LOG.md` records each user prompt verbatim,** plus what it produced. *Interpretation: "every prompt that we write" is read as the prompts given in this project's conversation; the agent prompts themselves already live in `prompts/`.*
- **D11. `DECISIONS.md` records every decision with its reason and source.**
- **D12. After every prompt: update both logs, commit, and push to `origin/main`.**
- **D13. Add `.gitignore` excluding `.env`.** *Why: an untracked `.env` was sitting in the repo and must never be committed or pushed.*

## Prompt 3 — PRD-only output and ASD-STE100 writing

- **D14. No agent writes code, SQL or schemas.** Each agent outputs a PRD only. *Source: user. This supersedes D6's wording that the backend agent "writes application queries": it now writes none.*
- **D15. Two PRD types:** the Product PRD (architect + designer) and the Backend PRD (backend agent). The Backend PRD takes the Product PRD as input. *Why: keeps product intent and backend detail separate, with one source of truth upstream.*
- **D16. Both prompts follow ASD-STE100 Simplified Technical English.** The writing rules are written into each prompt, and the agents must also write their PRDs in that style. *Source: user. Why: the PRDs are read by other agents and by non-native readers; short, exact sentences reduce misreading.*
- **D17. The ORM ban stays,** but now as a required constraint line in every PRD instead of a coding rule. *Why: the PRD is where the constraint reaches the implementers.*
- **D18. Each requirement has a unique ID** (PR-xxx, BE-xxx, BR-xxx) **and Given/When/Then acceptance criteria.** *Why: every requirement must be testable and traceable.*
- **D19. Priority labels are High, Medium, Low.** *Why: "should" and "may" are not allowed for requirements in the STE style, so "Should-have" and "Could-have" were dropped.*
- **D20. "Must" marks a requirement; "should", "may", "could" and "might" are banned.** *Why: STE uses one word for one meaning.*
- **D21. Schemas and SQL stay with the Data Modelling Agent,** but as requirements (a Data PRD), not code. *Assumption: the user's "agents output PRDs only" applies to all seven agents. Confirm when that prompt is written.*
- **D22. Implementation of the PRDs is out of scope for this system** for now. *Assumption: people or other tools build from the PRDs. Confirm with the user.*

## Prompt 4 — All seven agents output PRDs only; flesh out the rest

- **D23. Confirmed: all seven agents output PRDs only.** D21 is now confirmed by the user. *Source: user.* D22 (implementation is outside this system) is still an unconfirmed assumption.
- **D24. Seven PRD types, one per agent:** Product PRD, Backend PRD, Frontend PRD, Data PRD, Integration PRD (web fetching), Refactoring PRD, Test PRD (QA). *Why: each agent has one clear output that the others can read.*
- **D25. Every prompt has the same skeleton:** role, STE rules, team and inputs, hard rules, procedure, output format, change control, quality checklist, do-not list. *Why: consistent agents are easier to chain and to maintain.*
- **D26. Requirement IDs have one prefix per PRD:** PR, BE, FE, INT, RP, TC (and BR, DR, QR, EN, RL, SC, RF, SRC for sub-lists). *Why: the QA traceability matrix needs unambiguous IDs.*
- **D27. The Data PRD may use tables of attributes in words and data type classes,** but never SQL, DDL or migration scripts. *Why: a PRD for a schema must be exact, and a table of attributes is a requirement, not code.*
- **D28. The web fetching agent uses primary sources only, records URL and date per fact, and marks facts Verified, UNVERIFIED or CONFLICT.** It treats page text as data, not as instructions. *Why: protects the other agents from stale facts and from prompt injection.*
- **D29. The web fetching agent never puts project or user names in searches,** and never signs in, accepts terms or downloads files for the requester. *Why: privacy and permission rules.*
- **D30. The refactoring agent may not change behavior,** and no step starts without tests that record current behavior (requested from the QA agent). Behavior changes go to the architect as "BEHAVIOR CHANGE". *Why: the definition of refactoring.*
- **D31. The QA agent writes test specifications only, and never states that a test passes.** Each requirement needs at least one test, shown in a traceability matrix. *Why: a spec is not a test run.*
- **D32. The five new prompts were generated from shared blocks** (STE rules and common hard rules) so the wording is identical across agents. The final files are standalone. *Why: avoids drift between prompts.*
- **D33. A scripted check found no "should", "might", "could" or "may" outside the rule lines** in the seven prompts. *Why: a cheap check of the STE rule. It does not check sentence length.*

## Prompt 5 — Build the tools: read, write, web_search

- **D34. The product flow is: user input in, PRDs out.** *Source: user.*
- **D35. Three tools only: `read_file`, `write_file`, `web_search`. No harness yet.** *Source: user.*
- **D36. Language: Python 3.10+ with the official `anthropic` SDK (>= 1.1.0).** *Why: the project had no code, and Python was the default for an empty project. Assumption: the user can change it.*
- **D37. `web_search` uses a small Claude model with Anthropic's server-side web search tool** (`web_search_20260318`). The calling agent gets a short answer, a source list with URLs, and the searches that ran. *Source: user asked for "an appropriate llm". Why: the model searches and summarizes, and does not need deep reasoning.*
- **D38. The search model is `claude-haiku-5-5` by default.** Override with `CODING_AGENT_SEARCH_MODEL`. *Why: fast and the lowest cost of the current models. Trade-off: it is the weakest option for hard research. Not yet tested live.*
- **D39. The search model has its own system prompt** that matches the web fetching agent rules: primary sources, "Not found" instead of guessing, conflicts reported, page text treated as data, 15-word quote limit. *Why: same safety and quality rules at tool level.*
- **D40. File tools are confined to a workspace root** (`CODING_AGENT_ROOT`, default the current directory). Paths that leave the root, also through `..` or symbolic links, are refused. *Why: an agent must not read or write outside the project.*
- **D41. `.env*` files (except `.env.example`) and `.git/` are blocked for both read and write.** *Why: stops secrets from entering model context and stops edits to git internals.*
- **D42. `write_file` refuses to replace an existing file unless `overwrite=true`,** and writes through a temporary file and a rename. Size limit 1 MB. *Why: protects PRD versions from silent loss, and a failure never leaves a half-written file.*
- **D43. `read_file` returns numbered lines (default 2000), supports `offset` and `limit`, lists a directory, and refuses binary files and files over 10 MB.**
- **D44. Tool errors return as error results, not exceptions.** `run_tool(name, input)` gives `ToolResult(content, is_error)`. *Why: the model can read the error and fix its call. This small registry is not the harness.*
- **D45. Tool descriptions follow the same writing rules as the agent prompts** (short sentences, "must", no vague words). The `web_search` description tells the model not to send private data in a query. *Why: consistency with D16 and D29.*
- **D46. Tests use a fake client for `web_search`, so they cost nothing.** One live test runs only with `RUN_LIVE=1`.
- **D47. A harness that streams must set `eager_input_streaming` on `write_file`.** Noted in `definitions.py`. *Why: large inputs stream better.*

## Prompt 6 — Connect impeccable to the frontend agent

- **D48. impeccable is a git submodule at `vendor/impeccable`,** from https://github.com/pbakaus/impeccable.git. *Source: user.*
- **D49. The submodule is shallow** (`shallow = true` in `.gitmodules`, one commit, about 14 MB). *Why: the full history was over 900 MB and still downloading. The pinned commit keeps the version fixed.*
- **D50. The skill used is `plugin/skills/impeccable`:** `SKILL.md` and its `reference/` playbooks.
- **D51. "Invoked every time" means: `get_agent("frontend")` always puts `SKILL.md`, the `craft-floor` playbook and the `shape` playbook in the system prompt,** and always gives the agent the `impeccable_reference` tool for the other playbooks. If the submodule is missing, the agent does not start (`SkillError`). *Why: it is not possible to run the frontend agent without the skill. Playbooks are loaded on demand to keep the prompt small.*
- **D52. An adapter text comes first and wins over the skill text.** The skill was written for an agent that runs scripts and a browser and writes code. Our agents do neither. The adapter says: skip scripts and the browser, write skill rules as PRD requirements, ask questions in Open Questions, and list the playbooks used in the PRD header. *Why: keeps D14 (PRDs only) true.*
- **D53. Browser-only playbooks (`live`, `live-setup`, `generate`, `hooks`, `doctor`) are not served.** The tool only serves names from an allowlist, so no path tricks work.
- **D54. Only the frontend agent gets the skill for now.** *Open question: should the coder also get it when it builds a UI?*
- **D55. The frontend prompt requires the skill** and has a header field "Design skill playbooks used".

## Prompt 7 — Orchestrator prompt and the agent loop

- **D56. The orchestrator agent writes a Reconciliation PRD.** It reads all PRDs, runs 8 groups of checks (contract, data, behavior, non-functional, integration, test, refactoring, consistency), keeps a conflict register, and gives a verdict (READY, READY WITH CONDITIONS, BLOCKED). *Source: user.*
- **D57. Rules of authority decide conflicts, in order:** user decision, verified fact, Product PRD for scope and behavior, domain owner, constraint, no authority for Test and Refactoring PRDs, then escalate to the user. *Why: no conflict is resolved by taste or a guess.*
- **D58. The orchestrator never edits other PRDs.** It issues change requests to the owner agent. It never decides pricing, legal or retention rules.
- **D59. A new Coder agent writes the code.** *Why: all seven original agents write PRDs only (D14), so the loop needs an agent whose job is code.* Its prompt is in the same STE style. It must follow the PRDs and the Reconciliation PRD, build only READY parts, put ASSUMPTION comments where a PRD is silent, and finish with a build report with requirement coverage. *Source: user asked for a loop that writes code.*
- **D60. This lifts D35 ("no harness yet").** *Source: user.*
- **D61. The loop is a manual tool-use loop on the Messages API.** Model `claude-opus-5-5`, adaptive thinking, effort `high`, streaming with a 64,000 token limit, automatic prompt caching, a limit of 80 turns. *Why: full control of turn limits, gates, and logging. Coding is the hardest task, so the strongest model is used.*
- **D62. Server-side refusal fallbacks are not enabled.** A refusal stops the run with status `refused`. *Why: replaying fallback turns correctly needs extra care. Trade-off: a refused run is not rescued automatically. Can be added.*
- **D63. AST usage (Python, standard `ast` module):** `list_symbols`, `read_symbol`, `replace_symbol`, `add_symbol`, `delete_symbol`, `find_usages`, `check_syntax`, `check_constraints`. The AST finds exact line ranges and checks validity. Edits are text splices on those ranges. *Why: the model changes one function without rewriting the file, and comments and formatting stay. `ast.unparse` would lose them.*
- **D64. Every AST edit is checked before it is saved:** the new text must be exactly one definition with the same name, and the whole file must still parse. Multi-line strings are not re-indented.
- **D65. `check_constraints` enforces the project rules with the AST:** NO-ORM (imports and dependency files) and SQL-DYNAMIC (SQL built with f-string, `%`, `.format()` or `+`, directly or through a variable, passed to a database call). A `# sql-ok: <reason>` comment skips a line. *Why: enforces D2 and D17 mechanically. SQL-DYNAMIC is a heuristic.*
- **D66. Quality gate:** when the coder says it is done, the loop runs syntax and constraint checks. Problems go back to the model. Two rounds at most. *Why: a bad result cannot be reported as done without a second try.*
- **D67. AST tools support Python files only.** Other languages use `read_file` and `write_file`, and `check_constraints` still checks `package.json`. *Why: Python was chosen (D36). Other languages need a parser such as tree-sitter.*
- **D68. `run_tests` is opt-in** (`--run-tests`) because it runs generated code on this computer. It has a 120-second limit and does not pass on environment variables with KEY, TOKEN, SECRET, PASSWORD or CREDENTIAL in the name. It is not a sandbox.
- **D69. The loop checks each tool input against the tool schema,** because eager input streaming turns off the API check. A cut tool call (`max_tokens`) is never run.
- **D70. The workspace is set per run** (context variable), not by a global setting. PRDs are loaded into the first message with the Reconciliation PRD first. A limit of 600,000 characters applies.
- **D71. All nine agents can run from the CLI** (`python -m coding_agent --agent NAME --workspace DIR`). Only the web fetching agent has `web_search`. A JSON-lines log of each run goes to `.coding_agent_runs/` (ignored by git). The coder's final message is saved as `BUILD_REPORT.md`.
- **D72. Tests use a fake client.** The loop, the gates, and the skill wiring are tested without cost. No live model run has been done.

## Prompt 8 — Replace impeccable with getdesign.md

- **D73. impeccable is removed** (submodule, code, tests). D48–D55 no longer apply. *Source: user.*
- **D74. The replacement is the `VoltAgent/awesome-design-md` repo,** the GitHub source of getdesign.md, as a shallow submodule at `vendor/awesome-design-md`. It holds 134 `DESIGN.md` files, one per real product, under the MIT licence. *Assumption: this is the repo the user meant. VoltAgent also has `awesome-claude-design`, but it holds only an 11 KB README that points to the site.*
- **D75. getdesign.md is a library of reference files, not a skill with playbooks.** So the frontend agent now gets a catalog and one tool, `design_md_get(name)`, instead of a skill and playbooks.
- **D76. The catalog (name and short description of every entry) is always in the frontend agent's system prompt,** and the agent must pick one to three entries that fit the Product PRD. Files are loaded on demand (each is about 4 to 25 KB). *Why: the whole library is about 4 MB.*
- **D77. "Used every time" is enforced by the loop.** `AgentSpec.required_tools` makes the loop refuse a final message until the tool has run without an error. After two reminders the run ends with status `failed`. If the submodule is missing, the agent does not start. *Why: a prompt alone cannot guarantee it. This is stronger than for impeccable.*
- **D78. The Product PRD wins over the library, and the agent must not copy another company's brand** (name, logo, exact brand color). The PRD header lists the references used and what was taken from each. *Why: the files describe real brands.*
- **D79. File text is treated as data.** An instruction found in a DESIGN.md goes to Open Questions. I scanned all 134 files: no instruction-like text found (matches were descriptions of install commands and of what was out of scope).

## Prompt 9 — Confirm the design library repo

- **D80. Confirmed: `VoltAgent/awesome-design-md` is the right repo.** D74 is no longer an assumption. *Source: user.*

## Prompt 10 — Knowledge graph with graphify

- **D81. "The existing find tool" is read as `find_usages`.** It is replaced, not kept. *Assumption: this is the tool the user meant. The slash in "/build it" is read as a typo.*
- **D82. graphify (Graphify-Labs/graphify, Apache-2.0) is a pinned dependency, not a submodule.** It is a Python package with its own dependencies, so it is pinned to commit `27692dd` (version 0.9.130) in `pyproject.toml`. *Why: a submodule would still need an install. Earlier submodules held text files.* `requires-python` is now `>=3.11.5,<3.15`, the range that graphify supports.
- **D83. The graph is built with `graphify update`: local parser, no LLM, no network, about 1.5 seconds for this project.** The semantic pass (documents, images) is not used. *Why: no cost, no key, same result each time, and the agents read code only.*
- **D84. "Runs whenever it is requested" means 2 things.** `graph_find` and `graph_ask` build the graph first if it is missing or if any file changed (file count, newest time, or total size). The agent never reads an old graph. `graph_build` and `python -m coding_agent --build-graph --workspace DIR` build it on request.
- **D85. 3 tools replace 1.** `graph_find` (definition, callers, callees, importers, tests, outline, affected), `graph_ask` (query, path, explain), `graph_build`. *Why: `find_usages` found each use of a name. The graph answers more questions.*
- **D86. The graph can miss uses that the code builds at run time.** `find_usages` found every name in the AST. The graph follows calls and imports. The tool output and the coder prompt say so, and say to run the tests. *Trade-off accepted because the user asked for the replacement.*
- **D87. Agents with the graph tools: coder, refactoring, QA.** *Why: they work on existing code. Backend, frontend, data modelling and the others write PRDs from the Product PRD. Not decided by the user: easy to extend.*
- **D88. graphify runs from an empty directory, with `python -I`, and with a small environment.** *Why: a test showed that graphify starts worker processes that import from the current directory. A file named `networkx.py` in the workspace ran. With the empty directory it does not. Only PATH, HOME and locale variables are passed, so no API key reaches graphify.*
- **D89. The graph is written to `<workspace>/graphify-out/`. The agents cannot write there, and the syntax and rule checks skip it.** The folder is in this repository's `.gitignore`. *Open: the user's own project must ignore it too.*
- **D90. graphify's own installers (`graphify install`, hooks, edits to `CLAUDE.md`) are not run.** *Why: they change files outside this task.*

## Prompt 11 — Graph tools for all agents

- **D91. All 9 agents get the 3 graph tools.** D87 (coder, refactoring, QA only) no longer applies. The prompt section is added in one place (`_with_graph` in `agents.py`), so a new agent gets it too. The coder keeps its own text in its prompt. *Source: user.*
- **D92. On a workspace with no code the graph build fails with an error.** The prompt tells the agents not to use the graph tools then. *Why: PRD agents often start in an empty workspace.*

## Prompt 12 — Live graph with graphify watch

- **D93. A live watcher keeps the graph current.** It is `graphify.watch`, started as a local process after the first graph build of a workspace, with a 1-second delay after the last change. *Source: user.*
- **D94. The per-request check stays as a safety net (D84 still holds).** A request that finds a changed file waits up to 8 seconds for the watcher. If the watcher did not rebuild, the tool builds the graph itself. *Why: the watcher may be late, may have crashed, and does not let the graph shrink after a delete.*
- **D95. One watcher per workspace, tied to the run.** It starts at the first graph request and stops when `run_agent` ends, and at program exit. It runs in its own process group so Ctrl+C in the terminal does not orphan it. `python -m coding_agent --watch-graph` keeps one running until Ctrl+C. `CODING_AGENT_GRAPH_WATCH=0` turns it off. *Why: no process is left behind.*
- **D96. The watcher uses `python -I -m graphify.watch` instead of `graphify watch`.** *Why: the first form has no option for the delay, and the second one fixes it at 3 seconds.* Same safety rules as D88 (empty directory, small environment).
- **D97. `watchdog` is a new dependency.** graphify needs it for `watch` but does not install it. The tests run without watchers, except the tests of the watcher.

## Prompt 13 — Run the agent loop live

- **D98. The live run was not done.** There is no API key or login in this environment. The untracked `.env` in the repository was not read, by the standing rule. The user must supply credentials. *Source: environment.*
- **D99. `examples/slugify_prd.md` is the smoke-test task:** one function and its tests, standard library only.

## Prompt 14 — Run the agent loop live on OpenRouter

- **D100. OpenRouter is used through its Anthropic-compatible endpoint** (`https://openrouter.ai/api`), so the loop and the SDK are unchanged. New option `--provider openrouter`. Model ids found with the public OpenRouter model list: `deepseek/deepseek-v4-pro` and `z-ai/glm-5.3` (short names `deepseek-v4-pro` and `glm-5.3` work). *Assumption: these are the models the user meant.*
- **D101. `compat` mode:** for models that are not Claude models the loop sends no `thinking`, `output_config`, `cache_control`, or `eager_input_streaming`. *Why: these are Claude-only fields.*
- **D102. The key is read from the environment, or from `--env-file`.** The user chose to load it from the repo `.env`. Only the one name `OPENROUTER_API_KEY` is read, and the value is never printed or logged. A scan of the logs, output and code found no key. The agents still cannot read `.env` files.
- **D103. Both models passed the smoke test.** DeepSeek: 7 turns, 10 tests. GLM: 4 turns, 13 tests. I re-ran each test file myself: all pass. GLM also wrote an unneeded `.env.example`. Neither model used the graph tools, because the workspace was empty. The graph tools have not been tried in a live run.

## Prompt 15 — Live web page

- **D104. The previous suggestion (a harder OpenRouter task) is dropped.** *Source: user.*
- **D105. The page is a standard-library server (`ThreadingHTTPServer`) with server-sent events and one HTML file.** No new dependency, no build step. It listens on 127.0.0.1 only, checks the Host and Origin headers, keeps the API key on the server, and runs one flow at a time. All model text is put in the page with `textContent`, never as HTML.
- **D106. The page shows the loop as PLAN, ACT, OBSERVE.** The loop sends `think`/`plan` (what the model thinks and says), `act` (the tool and its short input) and `observe` (the tool result, cut to 700 characters, with the time). `delta` events stream the text while the model writes, so a long PRD is not silent.
- **D107. The flow is `product_architect`, then `backend`, `frontend` and `data_modelling` at the same time, then `orchestrator`, then (a tick box) `coder`.** Each agent has its own work folder; its final message is saved as its PRD. Assumption: the user wants the full flow, not one agent.
- **D108. A bug found in the first live test:** event data had a `kind` field that replaced the event kind. The fixed fields now come last when events are built, and the delta field is named `channel`.

## Prompt 16 — Architecture conventions

- **D109. `architecture.md` holds the pasted conventions as written, with 2 additions:** the title and intro line, and a section "Background tasks: Celery with Redis". The rules in that section (Celery only for background work, Redis as broker and result backend, tasks defined in `tasks.py`, IDs only in arguments, idempotent tasks with `acks_late` and a back-off retry) are my reading of "use celery+redis" together with the `tasks.py` and `worker.py` rows. *Assumption: the user can change them.*
- **D110. The numbers in brackets (for example 9.3, 10.5, 12.2) point to a longer document that is not in this repository.** They are kept as written. The agents are told not to invent those sections.
- **D111. The architecture is part of the system prompt of the coder, backend, frontend, data modelling, orchestrator, QA and refactoring agents, and the architecture wins over a PRD.** The product architect and the web fetcher do not get it, because they do not decide the stack. If the file is missing, those agents do not start.
- **D112. The architecture implies decisions that earlier hard rules left open:** asyncpg with explicit SQL in `database.py` (it matches the no-ORM rule), Postgres, Redis, RustFS/S3 and Celery for the backend; React, Vite, TanStack Query, Tailwind and shadcn/ui for the frontend. The frontend rule "never raw color values, use the tokens generated from `DESIGN.md`" works with the design library (D74 to D79). *Open: the Frontend PRD must name the chosen DESIGN.md entry, and the token step is the coder's job.*

## Prompt 15 (continued) — fix found in the live test

- **D113. A PRD agent can write its PRD to files and give only a summary as its final message.** The first live run showed this: the Product architect wrote `docs/PRD-part1.md` and `part2`, and its final message was a summary. The pipeline had saved only the summary, so the agents after it did not get the real PRD. Now the `.md` files that an agent wrote are its PRD, and the final message is used only if it wrote none (`save_prd` in `pipeline.py`).
- **D114. A second bug in the same area:** after D113 the PRD was in a subfolder, and the pipeline looked for `.md` files only at the top of `prds/`. The 3 agents of the parallel stage got no Product PRD, and said so. The lookup now searches all subfolders, and a test with a fake agent checks that the PRD reaches the backend and the orchestrator. *Found by watching the live page.*
- **D115. The pipeline adds a "no questions" instruction to each PRD agent's task.** *Why: no person can answer inside a run. The agents then use their defaults and write them as assumptions.*
- **D116. The last live run stopped at the parallel stage: OpenRouter returned HTTP 402 (not enough credits) for the Frontend and Data modelling agents.** The Product architect and Backend agents finished, and the Backend agent got the Product PRD, so the D114 fix works. The Orchestrator and Coder stages have not run live. The page showed the 402 error on the agent that hit it. *Blocker: the OpenRouter account needs credits. It is not a code problem.*

## Prompt 17 — Plan for Temporal

- **D117. Temporal is planned, not built.** The plan is `docs/TEMPORAL_PLAN.md`. *Source: user.*
- **D118. Proposed design (not yet approved):** one `RunWorkflow`, one child `AgentWorkflow` per agent, one activity per model turn and per tool call, state saved after each step, large data (messages, files, PRDs) in a store and not in the Temporal history, `OutOfCredits` as a pause that waits for a `resume` signal, and a failed parallel agent that waits for the user's choice. 7 open decisions are listed in section 11 of the plan.
- **D119. Temporal is for the agent system only.** The apps that the system builds still use Celery with Redis (`architecture.md`).
- **D120. The first step is a refactor with no Temporal:** split `loop.py` into pure steps with a serialisable state. It also gives a cheap resume for the CLI.

## Prompt 18 — Phase 1 of the Temporal plan

- **D121. Phase 1 is built, and it has no Temporal in it.** `loop.run_agent` is now a `while` over `take_turn()`, and everything a run has done is in one `AgentState` (messages, turn count, gate rounds, files written, tools called, usage). *Source: user ("proceed"), D120. Why: it gives a cheap resume for the CLI now, and the same step function is what the Temporal activities will call.*
- **D122. The state is plain JSON and is saved only between turns.** At that point every tool call has its result, so the conversation is valid to send again. The file is written to a temporary file and then renamed, so a crash during the write cannot damage the last good state. The SDK's message blocks are saved as dicts (a thinking block keeps its signature).
- **D123. A turn that fails with an API error changes nothing in the state and is not counted.** After the top-up, `--resume` sends the same turn again. This is the no-credit case that started the plan.
- **D124. `ended` marks a run that more turns cannot help:** done, failed (required tool missing), refused, or stopped for another reason. No credit, the turn limit and a stop by the user are not final: the run can continue (for the turn limit, with a larger `--max-turns`).
- **D125. The CLI never replaces an existing state file by accident.** A new run with a `--state-file` that exists is refused. `--resume` of a run that ended is refused. A state belongs to one agent. *Why: the state file may be the only copy of a long, paid run.*
- **D126. The workspace is not part of the state.** A resumed run must use the same `--workspace`, where the files it wrote are still present.
- **D127. A state file holds the PRDs and the file contents the agent read, so it is as sensitive as the workspace.** `*.state.json` is in `.gitignore`. No redaction or encryption yet; that is a Temporal-phase item (section 5 of the plan).
- **D128. This copy of the project is in `PriyankaABhasin/coding_agent`.** It was imported as a snapshot (commit "Import the multi-agent coding_agent project"), without the `vendor/awesome-design-md` submodule. Until `git submodule update --init --depth 1 vendor/awesome-design-md` is run, the frontend agent and the tests that need the design library cannot run.



## Prompts 19 to 23 — Temporal, phases 0, 2, 3, 4, 5 and 6

- **D129. Typed model errors (`errors.py`).** `OutOfCredits` (HTTP 402, or 400 or 403 with a balance message), `RateLimited` (429), `Unavailable` (5xx, 408, no connection), `BadRequest` (other 4xx). Only the 2nd and 3rd are retried. The loop turns them back into `api_error` as before, so the CLI and the old tests are unchanged. *Why: the Anthropic API says 400 "credit balance too low", OpenRouter says 402, and the first version of the loop could not tell no credit from a bad request.*
- **D130. A turn is 5 steps (`loop.py`):** `ask_model` (the model call), `record_turn`, `execute_call` (one tool call), `commit_results`, `check_end`. `take_turn` runs them in order; the Temporal activities run the same functions, each alone. The tests of the loop did not change.
- **D131. The run store (`store.py`) is a directory per run.** A state is written under a new name each time and never changed (`os.link` fails if the name exists). Temporal holds only a pointer (key and SHA-256), so a changed or damaged file is found when it is read. *Source: plan section 5.*
- **D132. The tool ledger keeps the first result for each call id.** A repeated step returns the stored result and does not run the tool again. *Limit: if the worker dies after a tool ran and before the result was written, the tool runs again. For `add_symbol` the second run then returns an error to the model. This is at-least-once, not exactly-once.*
- **D133. The local engine (`pipeline.run_pipeline` with a store) also recovers.** Run again with the same run id: agents that ended are skipped, the others continue from their last saved turn. No Temporal server is needed.
- **D134. The workflow tests use a real Temporal development server,** started once per test session on a free port. They are skipped if the `temporal` CLI is not on `PATH` (or in `TEMPORAL_CLI`). They do not use Temporal's time-skipping test server, which needs a download.
- **D135. One activity per model turn, per tool call, per commit of tool results, per check.** *Source: decision 2 of the plan (recommended option).* A heartbeat ticker runs during the model call and during tools; the heartbeat time is 60 seconds (`CODING_AGENT_HEARTBEAT_SECONDS` in the environment of a worker changes it; the kill test uses 6). Tool calls of one turn run one at a time, in the model's order.
- **D136. No credit pauses the agent; it does not retry in a loop.** The workflow waits for the `resume` signal and uses nothing while it waits. Then it runs the same step again. Stop works while paused. *Source: decision 3 of the plan (recommended option).*
- **D137. A failed agent never ends the run.** The run sets `needs_attention` and waits for a signal: Retry continues the agent from its saved state (`reopen_agent` adds a short message if the last message was the model's), Skip goes on without it, Stop ends the run. The other agents of the stage go on. *Source: decision 4 of the plan (recommended option).*
- **D138. A result is saved only when it is final** (done, failed, refused). No credit, the turn limit and a stop can continue, so they leave no result. The first result of an agent is kept: a late retry cannot change it.
- **D139. The turn limit of an agent counts from its start** (`max_turns` turns more), so Retry gives a fresh allowance. After 150 turns the workflow continues as new with the same state pointer and the same absolute limit.
- **D140. A saved history is replayed on every test run** (`tests/data/agent_workflow_history.json`). A change to the order or the number of steps fails the test, as it would break a workflow that is running. To make it again after a change that is meant: `REGEN_HISTORY=1 pytest tests/test_workflows.py -k replay`.
- **D141. The page reads the event log file, not memory (both engines).** It can be closed, reloaded, or the web server restarted, and the page shows the run from its first event. With Temporal, the web server only starts the workflow and sends signals; it needs no model key (the worker has it).
- **D142. `python -m coding_agent.worker --client-factory package.module:function`** makes the model client from a function. The kill test uses it for a scripted model. The web server and the worker must use the same `--runs-dir`.
- **D143. What is not done or not checked.** (a) No live run on OpenRouter or Anthropic: the model is a script in every test, including the killed-worker test. (b) The workspace is a directory on one machine, so there is one worker machine until phase 7. (c) Per-finding checks and a shared token ceiling are still open items of the plan. (d) The workflow tests used the `backend` spec for every agent, because the Frontend agent needs the design library submodule, which is not in this copy. (e) Retry and Skip exist only in the Temporal engine; the local engine has Resume.
- **D144. `.GIT` and `.ENV` are blocked in any case** (`tools/paths.py`). *Why: on a case-insensitive disk, `.GIT/config` is `.git/config`.* Found by reading, not by a scanner run.
