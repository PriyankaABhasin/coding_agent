# Plan: durable agents with Temporal

Status: phases 0 to 6 are built (see Prompts 18 to 23 in `PROMPT_LOG.md` and decisions D121 to D144). Phase 7 (object-store workspace, workers on more than one machine, versioning, retention, alerts) is not. This file answers "how does each agent need to be built so that a crash, such as running out of credits, resumes at the stage where it stopped".

## 1. The problem, from the live runs

- The web page runs the flow in one Python process (`pipeline.py` calls `loop.run_agent`). All state is in memory: the message list of each agent, the set of tools it has called, the gate rounds, the token count, the stage results.
- On an OpenRouter 402 (no credits) the agent ended as `api_error`. The stage failed, the run failed, and the state of the other agents was not kept in any form that can restart the run.
- The same is true for a crash of the server, a closed laptop, a rate limit, or a network drop.

Goal: every agent saves its state after every step. A run that stops for any reason can continue from its last step, not from the start. Work that finished (a PRD, a tool call, a model turn) is not paid for twice.

## 2. What Temporal gives, and what it does not

| Temporal does | Temporal does not |
|---|---|
| Keeps the history of each workflow on the server. After a crash, the workflow code replays from that history and continues. | Save the state of a half-finished model call. A turn that was in flight is sent again. |
| Runs each step (an "activity") with a timeout and a retry policy. | Make our code deterministic. The workflow code must be (section 4). |
| Lets a workflow wait for a signal for any length of time (a pause that costs nothing). | Hold large data. A payload is limited to about 2 MB, and one workflow history to 51,200 events or 50 MB ([limits](https://docs.temporal.io/workflow-execution/limits)). |
| Shows every step in a web UI and lets you reset a workflow to an earlier event. | Share files between machines. The workspace needs its own durable store (section 5). |

The Python SDK `temporalio` is at version 1.38.0 and lists Python 3.14, which our venv uses. A local development server is enough to start (`temporal server start-dev`).

Temporal is for the orchestration of the agent system. It is not the "Celery with Redis" of `architecture.md`. That rule is for the apps that the system builds. The two do not touch.

## 3. The shape of the workflows

```
RunWorkflow(run_id, request, options)               one per user request
 |
 |- stage 1   AgentWorkflow(product_architect)       child workflow
 |- stage 2   AgentWorkflow(backend)  \
 |            AgentWorkflow(frontend)  } at the same time, child workflows
 |            AgentWorkflow(data_modelling) /
 |- stage 3   AgentWorkflow(orchestrator)
 |- stage 4   AgentWorkflow(coder)                   only if chosen
 |- later     qa, refactoring (not in the flow yet)

AgentWorkflow(agent, inputs)                         the plan / act / observe loop, durable
  repeat:
     activity  model_turn(state_ref)        PLAN     one model call, streamed to the page
     activity  run_tool(call)  x N          ACT, OBSERVE   one activity per tool call
     (the workflow updates its state after each activity)
  on end_turn: activity run_gates(...); loop again if there are problems; then finish
```

Each box in the loop maps to one step that Temporal records. The page's PLAN, ACT and OBSERVE rows are the same steps, so the page can show the history.

Why child workflows for agents: each agent gets its own history (it stays small), its own status in the Temporal UI, and it can be reset or retried alone. In stage 2, one failed agent does not cancel the other two. The parent waits for all three, then pauses on the failed ones.

## 4. Rules for the code (determinism)

The workflow code is replayed, so it must give the same result each time.

- No model calls, file access, time, random numbers, or network in workflow code. All of that is in activities. The workflow uses `workflow.now()` and `workflow.uuid4()`.
- No change to the order or the number of steps in a workflow that is running, unless it is guarded with `workflow.patched(...)` or a new workflow version. A change to a prompt is not a workflow change, because the prompt is an input of an activity. But the prompt version must be recorded in the workflow input, so a resumed run uses the same prompt as the first part of the run.
- The loop in `loop.py` today mixes decisions (what to do next) and effects (call the model, run a tool). The first job is to split them (phase 1).

## 5. State: what is saved, and where

Saved by the workflow (small, in the Temporal history):

- turn number, tools called without error (the `required_tools` check), gate rounds, token usage, status
- the list of files the agent wrote (names only)
- the pointer (key and hash) to the message list in the store

Saved in a store, not in the history (the "claim check" pattern):

- the message list (the model's conversation) after each turn
- the tool results, when large
- the workspace: PRDs and code
- every PRD, as an artifact of its stage, with a version

The store, first version: a directory on one machine (a `runs/<run_id>/` folder). Next version: an object store (S3-compatible, such as RustFS, which `architecture.md` already uses for the apps), so that workers on other machines can read it.

Why: a message list for a long coder run is hundreds of KB to several MB. It would break the 2 MB payload limit and slow every replay.

Each activity must be safe to run twice (section 6). The activity gets the pointer, loads the state, does one step, writes the new state under a new key, and returns the new pointer. It never overwrites an old state. The workflow keeps only the newest pointer, so a retry cannot damage a good state.

## 6. The activities

| Activity | Does | Retry rule | Safe to run twice? |
|---|---|---|---|
| `model_turn` | Sends the messages to the model, streams text to the event bus, returns the turn (text, tool calls, usage) and stores the new message list | Retry on 429, 5xx, connection errors, with a back-off. Pause on 402 (section 7). No retry on a refusal or on a 400. | Yes. The state is read from the pointer and the output is written under a new key. It can cost tokens twice. |
| `run_tool` | Runs one tool call (read, write, symbol edits, graph, design library) in the run's workspace | A tool error (such as "file not found") is a normal result, not a failure. Retry only on a worker crash. | `read_file`, graph, design: yes. `write_file` with `overwrite`: yes. `add_symbol`, `delete_symbol`, `replace_symbol`: no, so each call gets a `call_id`, and the result is stored under that id; a second run returns the stored result. |
| `run_gates` | The coder's syntax and rule checks | Retry on a crash | Yes (read only) |
| `run_tests` | Runs pytest in the workspace | No automatic retry after a timeout | Yes, but it can be slow. Heartbeat every few seconds. |
| `save_artifact` | Stores a PRD or the build report | Retry | Yes (versioned key) |
| `emit_event` | Sends an event to the page's event log | Retry, best effort | Yes (events have ids) |
| `web_search` | The web fetching agent's search (its own LLM call) | Same as `model_turn` | Yes |

All long activities send a heartbeat, so a dead worker is found in seconds and a cancel reaches the activity ([activity timeouts](https://docs.temporal.io/develop/python/activities/timeouts)). The heartbeat can carry the progress, so a retry knows where the last attempt stopped.

## 7. Failure rules (what "crash" means)

| Failure | Today | With Temporal |
|---|---|---|
| Process or server crash | Run lost | The worker restarts, the workflow replays, the run continues at the last finished step. A model turn that was in flight is sent again. |
| 429 rate limit, 5xx, network drop | Run ends | Automatic retry with a back-off (for example 2 s up to 2 min). |
| **402 out of credits** | Run ends | The activity raises a typed error `OutOfCredits`. The agent workflow does not fail. It moves to `PAUSED_NO_CREDITS`, sends an event to the page, and waits for the signal `resume`. After a top-up you click "Resume" and it continues at the same step. It uses no resources while it waits. |
| A model refusal | Run ends | Non-retryable. The agent ends as `refused`, as now. The parent decides (section 8). |
| A bad request (400) | Run ends | Non-retryable. The agent ends as `failed` with the message. |
| A tool bug | Tool returns an error to the model | The same. The error is data for the model. |
| The user presses Stop | A flag in memory | A cancel signal to the workflow; it reaches the running activity at its next heartbeat. |

A non-retryable error must be an `ApplicationError` with `non_retryable=True`, and it must not be wrapped in a generic error, or the flag is lost ([error handling](https://docs.temporal.io/develop/python/failure-detection)).

## 8. How each agent is implemented

All 9 agents share one `AgentWorkflow`. What is different is the agent spec (prompt, tools, gates, required tools, report file), which is data. The table lists what each agent needs on top of the shared loop.

| Agent | Stage | Needs beyond the shared loop |
|---|---|---|
| `product_architect` | 1 | Output is PRD files in its work folder. `save_artifact` stores them as `01_product_prd`. The stage ends when they are saved. If it fails, nothing later starts. |
| `backend` | 2 (parallel) | Reads the Product PRD artifact at start. Own work folder. Failure does not cancel its siblings. |
| `frontend` | 2 (parallel) | Same, plus the design library. `required_tools` (`design_md_get`) is part of the saved state, so the rule "load a design file before you finish" still holds after a restart. The library is read only, so its calls are safe to run twice. |
| `data_modelling` | 2 (parallel) | Same as `backend`. |
| `orchestrator` | 3 | Starts only when all stage 2 agents are `done`, or the user chose to continue without a failed one (recorded in the Reconciliation PRD as a conflict). Reads all PRD artifacts. Output: the Reconciliation PRD. Needs the 600k-character cap check as a separate activity, before the first model turn. |
| `coder` | 4 (optional) | The heaviest. Own workspace (`app/`), which must survive a restart. Many turns, so the workflow uses **continue-as-new** after about 150 turns: it starts a new run of itself with the latest state pointer. Symbol-edit tools use the `call_id` rule. `code_gate` rounds (maximum 2) are in the saved state. `run_tests` is opt-in, as now. The graph watcher is a local process: it is started again by the first graph tool call after a restart (the existing fallback already handles a stale graph). |
| `qa` | later | Runs after the coder, on the code and the PRDs. Same loop. Output: test PRD. |
| `refactoring` | later | Runs after the coder. Same loop. Output: refactoring PRD. |
| `web_fetching` | on request | Has the `web_search` tool, which is its own model call. It is an activity with its own retry rule and its own cost. |

`RunWorkflow` (the parent):

- starts the stages in order, and the three stage 2 children together;
- keeps a small record per agent (status, artifact keys, tokens) that the page reads with a query;
- on a child failure it does not end. It sets the run to `NEEDS_ATTENTION`, and waits for a signal: `retry_agent(name)`, `skip_agent(name)` or `stop`;
- on `resume` after a 402 it sends the signal to every paused child at once.

## 9. The page and the event log

The page now reads events from memory in the web server. That does not survive a restart. Change:

- The `emit_event` activity writes each event (plan, act, observe, delta, stage) to a durable log, first version a file per run (JSON lines), later Redis Streams. The page reads from that log and can reconnect and replay from any event id. (`web.py` already supports `Last-Event-ID`.)
- Streamed text (`delta`) is sent by the `model_turn` activity straight to the log, not through the workflow, because an activity cannot stream to a workflow. If the activity is retried, the log gets a `retry` marker and the page shows that the turn started again.
- The page gets two new controls: "Resume" (after a pause) and per-agent "Retry" / "Skip".
- The page shows the Temporal workflow id of each agent, with a link to the Temporal UI.

## 10. Phases

Each phase can be merged and tested alone, and the system keeps working after each one.

| Phase | Work | Done when |
|---|---|---|
| 0 | Decisions in section 11. Install the Temporal CLI (or run it in Docker). Add `temporalio` to `pyproject.toml`. | A dev server runs and a hello-world workflow completes. |
| 1 | **Split `loop.py` into pure steps** (no Temporal): `model_turn(state) -> turn`, `run_tool(state, call) -> result`, `next_action(state)`. State becomes one serialisable object. The current loop calls them in a `while`. | All 84 tests still pass, and the state can be written to JSON and read back. |
| 2 | State store and artifacts (the directory version). Tool `call_id` idempotency. Typed errors (`OutOfCredits`, `RateLimited`, `Refused`, `BadRequest`) mapped from the SDK errors. | A test kills the loop after any step and resumes from the saved state with the same final result (fake client). |
| 3 | Activities for the steps in section 6, with timeouts, heartbeats and retry policies. | Each activity runs alone in a test with Temporal's test environment. |
| 4 | `AgentWorkflow` (the loop, gates, required tools, continue-as-new, pause and resume). | A fake-model workflow test passes, including: a 402 then a `resume` signal, a worker killed in the middle, and a replay test of a saved history. |
| 5 | `RunWorkflow` (stages, parallel children, `NEEDS_ATTENTION`, signals). | The whole flow runs with fake models; a failed stage 2 child can be retried alone. |
| 6 | Event log, the page controls, a worker process (`python -m coding_agent.worker`), and the web server starts workflows instead of threads. | A real run on OpenRouter: kill the worker in the middle of the Backend agent, start it again, the run completes. A real 402 shows "Paused: out of credits", then "Resume" works. |
| 7 | Object-store workspace, workers on more than one machine, versioning of workflows, retention, alerts. | Two workers share one run. |

## 11. Decisions that I need from you

1. **Where does Temporal run?** Recommended: the local development server for now (no account, state in a file); Temporal Cloud or a self-hosted server later. The development server keeps history in a file, which is enough to show the crash recovery.
2. **Grain of the checkpoint.** Recommended: one activity per model turn and one per tool call (as in section 3). The alternative is one activity per whole agent run, which is simpler but loses the whole agent on a crash. This is the main design choice.
3. **What happens at a 402.** Recommended: pause and wait for a `resume` signal, as in section 7. The alternative is to retry for hours with a long back-off, which needs no click but hides the problem.
4. **Retry or skip a failed parallel agent.** Recommended: the run waits for your choice (`NEEDS_ATTENTION`). The alternative is to continue with the PRDs that exist.
5. **Where the workspace lives** in the first version: a local directory (one worker machine) or an object store from the start.
6. **Scope of the first release:** the full flow of section 3 (recommended), or the PRD stages only, with the coder after.
7. **Should the coder's `run_tests` run inside the worker?** It runs generated code on the worker's machine. A sandbox (container) is the safer place. This is a separate decision, and it applies without Temporal too.

## 12. Risks

- **Determinism mistakes** are the most common problem. Mitigation: the loop logic lives in pure functions with tests, and a replay test runs on every change.
- **Cost of a repeated turn.** A crash during a long model call pays for it twice. Mitigation: streamed text is kept in the log, so the page does not lose it, and a short turn (smaller `max_tokens`, more tool calls) loses less.
- **State size.** The message list can be large. Mitigation: claim check (section 5), and trim of old tool results is a later option.
- **History size.** A coder with 150 turns and 3 tool calls per turn is about 2,000 events, far under 51,200. Continue-as-new covers longer runs.
- **Worker restart and the graph watcher or a half-written file.** Writes are already atomic (`atomic_write_bytes`); the watcher is started on demand.
- **Two ways to run the agents** (the CLI and the workflow) can drift. Mitigation: both call the same step functions from phase 1. The CLI can keep the simple `while` loop with the state saved to a file, which is also a cheap resume without a Temporal server.

Sources: [Temporal workflow execution limits](https://docs.temporal.io/workflow-execution/limits), [Python activity timeouts and heartbeats](https://docs.temporal.io/develop/python/activities/timeouts), [Python error handling](https://docs.temporal.io/develop/python/failure-detection).

## 13. How to run it (built)

```
temporal server start-dev                                          # 1. the Temporal server
python -m coding_agent.worker --runs-dir runs --provider openrouter --env-file .env   # 2. the worker: runs the agents
python -m coding_agent.web --runs-dir runs                         # 3. the page: http://127.0.0.1:8765
python -m coding_agent.web --engine local --env-file .env          # no Temporal: the agents run in the web process
```

- Out of credit: the agent shows "paused" and waits. Add credit, press **Resume** on the page. It continues at the same step.
- Kill the worker (or close the laptop) in the middle of a run: start the worker again. The run continues from the last finished step. A model call that was cut is sent again.
- A failed agent: **Retry** continues it from its last saved step, **Skip** goes on without it.
- Where things are: `runs/<run_id>/` holds the saved states, the ledger, the PRD artifacts, the workspaces and `events.jsonl`. These files contain your code and PRDs; do not share the folder.
- Tests: `pytest` (the workflow tests start a real dev server and are skipped if the `temporal` CLI is missing).
