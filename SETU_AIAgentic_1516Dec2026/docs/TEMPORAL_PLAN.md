# Plan: durable agents with Temporal

Status: phases 1 and 2, and a first cut of 3 and 4, are built (see "Built so far" at the end). The rest is still plan. It answers: "how does each agent need to be built so that a crash, such as running out of credits, resumes at the stage where it stopped?"

It builds on Chapter 3 (`reviewer/temporal/`, [ch3_lab.md](ch3_lab.md)), which already runs the review as a workflow. This plan says what that layer still lacks.

## 1. The problem

What happened: the agents crashed when the model balance ran out.

What the code does today:

- The Chapter 3 workflow runs `plan_activity`, then one `specialist_activity` per specialist in parallel, then `verify_and_merge_activity`, then waits for a human on high or critical findings.
- **Out of credit is treated as permanent.** Anthropic reports "credit balance too low" as a 400 `BadRequestError`. `activities._call` turns that into a non-retryable `ApplicationError`, so the specialist ends as `activity_failed` and the report is `incomplete`. `tests/test_temporal_workflow.py` uses this exact message as its failing case.
- **The OpenRouter path is not mapped.** `llm.chat` raises `LLMError(status=402)`. `_call` only knows `anthropic` exceptions, so a 402 is retried 6 times (about 2 minutes of back-off) and then fails. A top-up takes longer than that.
- **A retry restarts a specialist at step 1.** The whole agent loop (`harness.run_agent`) is one activity. Its state lives only in memory: the message list, the `Budget` counters, the `Hooks` repeat and cycle history, the `repaired` flag, and (for compliance) the set of controls `search_controls` returned. The heartbeat carries only the step number. Tokens already spent are paid for again.
- **The verifier repeats work.** `verify()` calls the model once per finding, in series, inside one activity. A crash re-verifies every finding.
- **The token ceiling is not enforced in the Temporal path.** `review.py` shares one ceiling across planner, specialists and verifier. In the workflow the specialists run in parallel and each gets its own full budget.
- **The function-level agent has no durability at all.** `web/app.py` runs `agent.review_function` on a thread pool. One failed function becomes an error entry, and a crash loses the upload.

Goal: every agent saves its state after every step. A run that stops for any reason continues from its last step, not from the start. Finished work (a plan, a model turn, a verdict) is not paid for twice. Running out of credit pauses the run instead of ending it.

## 2. What Temporal gives, and what it does not

| Temporal does | Temporal does not |
|---|---|
| Keeps each workflow's history on the server. After a crash, the workflow code replays from that history and continues. | Save the state of a half-finished model call. A turn that was in flight is sent again. |
| Runs each step (an "activity") with a timeout and a retry policy. | Make our code deterministic. Workflow code must be (section 4). |
| Lets a workflow wait for a signal for any length of time. A pause costs nothing. | Hold large data. A payload is limited to about 2 MB, and one workflow history to 51,200 events or 50 MB ([limits](https://docs.temporal.io/workflow-execution/limits)). |
| Shows every step in a web UI and lets you reset a workflow to an earlier event. | Share files between machines. Anything big needs its own store (section 5). |

The lab already uses `temporal server start-dev` and the `temporalio` package, so phase 0 needs no new infrastructure.

## 3. The shape of the workflows

```
ReviewWorkflow(commit, options)                       one per commit (exists today)
 |
 |- stage 1   plan_activity                            planner: one forced call
 |- stage 2   AgentWorkflow(security)   \
 |            AgentWorkflow(compliance) /              child workflows, at the same time
 |- stage 3   verify: one activity per finding         verifier, bounded concurrency
 |- stage 4   merge_activity                           deterministic, no model call
 |- stage 5   wait for approval signal                 exists today

AgentWorkflow(specialist, brief, checkpoint)          the plan / act / observe loop, durable
  repeat:
     activity  model_turn(state_ref)        PLAN       one model call
     activity  run_tools(calls)             ACT, OBSERVE   read-only tools, one activity per turn
     (the workflow keeps the newest state pointer and the counters)
  on submit: validate; one repair turn if invalid (as today); finish
  on OutOfCredits: set status PAUSED_NO_CREDITS, wait for signal resume, go on from the same turn
```

Why child workflows for the specialists: each gets its own small history, its own status in the Temporal UI, and can be retried or reset alone. One failed specialist does not cancel the other, as today, and now it can be re-run on its own.

## 4. Rules for the code (determinism)

Workflow code is replayed, so it must give the same result each time.

- No model calls, file access, git, clock, random numbers or network in workflow code. All of that is in activities. Use `workflow.now()` for time. (The existing `ReviewWorkflow` already follows this, and the tracing spans are deliberately created in activities only.)
- Do not change the order or number of steps in a running workflow unless the change is guarded with `workflow.patched(...)` or a new workflow version. A prompt change is not a workflow change, because the prompt is read inside an activity. But record the prompt and model names in the workflow input, so a resumed run uses the same ones as the first part.
- `harness.run_agent` today mixes decisions (what happens next) and effects (call the model, run a tool). The first job is to split them (phase 1).

## 5. State: what is saved, and where

Saved in the workflow (small, in the history):

- turn number, `Budget` counters (steps, tokens), the `repaired` flag, status
- the tool-call history the loop guard needs (labels only)
- the pointer (key and hash) to the newest checkpoint in the store
- for compliance: the IDs of the controls shown so far (needed so citation validation still accepts valid citations after a resume)

Saved in a store, not in the history (the "claim check" pattern):

- the message list after each turn, as plain dicts (SDK `response.content` objects are converted to dicts when saved)
- large tool results, such as a big diff or file

Not saved, because it is recomputed from the commit: the checker's context pack and scanner signals, and the diff.

The store, first version: a directory (`work/runs/<workflow_id>/`). Later: an object store, so workers on other machines can read it.

Rules:

- A checkpoint is taken only at a step boundary, after the model's reply and all its tool results are in the message list. A `tool_use` is never saved without its `tool_result`.
- An activity gets the pointer, loads the state, does one step, writes the new state under a new key, and returns the new pointer. It never overwrites an old state, so a retry cannot damage a good one.
- **Checkpoints hold repository code.** They must go through the Chapter 7 `Redactor`, be covered by `scripts/erase_subject.py` (Chapter 8), and be protected like the code under review. The same applies to the history, which already holds the redaction key. A Temporal payload codec that encrypts payloads is the planned control.

## 6. The activities

| Activity | Does | Retry rule | Safe to run twice? |
|---|---|---|---|
| `plan_activity` | One forced planner call, plus the routing rules | Retry on 429, 5xx, connection errors. Pause on out of credit. No retry on 401, 403 or 400. | Yes. It can cost tokens twice. |
| `model_turn` | Sends the saved messages to the model, returns the turn and the new state pointer | Same rule as above | Yes. State is read from a pointer and written under a new key. |
| `run_tools` | Runs the turn's tool calls (all read-only: `get_diff`, `read_file`, `search_code`, `find_callers`, `search_controls`, and the optional MCP tools) | A tool error is a normal result for the model, not a failure. Retry only on a worker crash. | Yes, they only read the repo at a fixed commit. |
| `verify_finding` | One independent verdict for one finding (claim and code window only) | Same rule as `model_turn` | Yes |
| `merge_activity` | Scanner cross-check, injection detector, merge, severity, report, redaction | Retry on a crash | Yes. No model call, no cost. |
| `emit_status` | Writes a progress event for a page or CI to read | Retry, best effort | Yes (events have ids) |

All model-calling activities send a heartbeat, with the step number in it, so a dead worker is found in seconds. The heartbeat timeout stays shorter than the longest single call, and the existing `keep_alive` ticker covers one slow call.

## 7. Failure rules (what "crash" means)

| Failure | Today | With the plan |
|---|---|---|
| Worker or process crash | The attempt is retried, from step 1 | The attempt is retried from the last checkpoint. A turn that was in flight is sent again. |
| 429, 5xx, network drop | Temporal retries with back-off, from step 1 | Same back-off, resuming from the checkpoint. |
| **Out of credit** (Anthropic 400 with the balance message, OpenRouter 402) | Non-retryable, so the specialist is `activity_failed` and the report is `incomplete` | The activity raises a typed `OutOfCredits`. The agent does not fail. It goes to `PAUSED_NO_CREDITS`, sends a status event, and waits for the `resume` signal. After a top-up, it continues at the same turn. A pause uses no retry attempts and no resources. |
| Bad key (401, 403) | Non-retryable | Same. |
| Other 400 (malformed request) | Non-retryable | Same. A context overflow is already handled inside the loop. |
| Model refusal | The specialist stops, `stopped_without_report` | Same. The review is `incomplete`. |
| A tool bug | The tool returns `ERROR:` text to the model | Same. The error is data for the model. |
| No `resume` before the pause timeout | Not applicable | The agent ends as `incomplete` with its checkpoint kept, never dropped silently. |

Detection lives in one place: `llm.is_out_of_credit(exc)`, which checks status 402 and, for Anthropic's 400, the balance message. Text matching is fragile, so it is a single function with a test. A non-retryable error must be an `ApplicationError(non_retryable=True)` and must not be wrapped in a generic error, or the flag is lost ([error handling](https://docs.temporal.io/develop/python/failure-detection)).

## 8. How each agent is implemented

The two specialists share one `AgentWorkflow`. What differs is the specialist spec (prompt, tools, validator, budget), which is already data in `specialists.SPECIALISTS`.

| Agent | Needs beyond the shared loop |
|---|---|
| `planner` | Stateless, one activity. Its output (specialists and briefs) goes into the history. Add only the error classification. |
| `security` (the checker) | Recompute `checker.prepare` (context pack and scanner signals) at the start of each attempt, not stored. The rubric (`apply_rubric`) runs at the end in code, so a resumed run gets the same severities. Its signals go on to the cross-check, so the final result keeps them. |
| `compliance` | The set of retrieved controls is part of the checkpoint, because `cite.require_controls` validates findings against it. The `get_policy` switch is recorded in the workflow input. Its `search_controls` tool needs the knowledge base database (pgvector) to be reachable from the worker. |
| `verifier` | One `verify_finding` activity per finding, run with a concurrency limit. The workflow decides the sort into confirmed, needs human and rejected from the stored verdicts, using the same `THRESHOLD` and `BLOCKING` rules. It sees only the claim and the code window, never the specialist's reasoning, so independence is unchanged. |
| merge, cross-check, injection detector | One deterministic activity after verification. A rejected finding of high or critical severity still goes to a human, as today. |
| function-level agent (`agent.py`, `web/app.py`) | A separate workflow: one child per function, each a short loop (at most 6 steps). Messages are already plain dicts, so checkpoints are simple. One function failing stays an error entry, as now. The upload is stored first, because the agent's read tools look inside that folder. Do this last. |

`ReviewWorkflow` (the parent):

- keeps the shared token ceiling as workflow state and gives each child only what is left. The serial path in `review.py` and the workflow then enforce the same limit.
- keeps a small record per agent (status, tokens, pointer) that a query returns. The existing `current_status` query grows into this.
- on out of credit, signals every paused child at once with one `resume` signal.
- on a child failure after retries, marks the run `NEEDS_ATTENTION` and waits for `retry_agent(name)`, `skip_agent(name)` or `stop`. A skipped agent makes the report `incomplete`, never complete.

## 9. Status, signals and tooling

- New signals: `resume`, `retry_agent`, `skip_agent`. The existing `approve` signal stays. `reviewer/temporal/signal.py` and `status.py` get matching commands, so the lab flow is the same: start, kill the worker, restart, query, signal.
- `status.py` shows per-agent status and the turn number.
- The CI gate (Chapter 9) treats `PAUSED_NO_CREDITS` and `NEEDS_ATTENTION` as "not passed yet", never as a pass.
- Lab aid, like `FAKE_RATE_LIMITS`: `FAKE_NO_CREDIT=N` makes the model call raise `OutOfCredits` at turn N, so the pause and resume can be shown without spending money. It must never be set outside the lab.

## 10. Phases

Each phase can be merged and tested alone, and the system keeps working after each one.

| Phase | Work | Done when |
|---|---|---|
| 0 | Decisions in section 11. | The decisions are written down. |
| 1 | **Split `harness.run_agent` into pure steps** (no Temporal): an `AgentState` dataclass, `step(state) -> state`, and `run_agent` as a `while` over `step`. State can be written to JSON and read back. | The existing tests pass, and a test stops the loop after any step and finishes from the saved state with the same result (fake client). |
| 2 | Typed errors: `llm.is_out_of_credit`, `OutOfCredits`, mapped for both the Anthropic and the OpenRouter paths. Checkpoint store (directory version) with redaction. | Unit tests for each error class. A 402 and the 400 balance message both map to `OutOfCredits`. |
| 3 | Activities from section 6, with timeouts, heartbeats and retry policies. | Each activity runs alone in `ActivityEnvironment`. |
| 4 | `AgentWorkflow`: the loop, pause and resume, the shared ceiling. | A time-skipping test: out of credit at turn 3, then `resume`, then the model is called only for the turns not done before. Also a worker killed in the middle, and a replay test of a saved history. |
| 5 | Per-finding verification and the `ReviewWorkflow` changes (parallel children, `NEEDS_ATTENTION`, new signals). | The whole flow runs with the fake model. A failed specialist can be retried alone. |
| 6 | Tooling (section 9) and the lab update in `ch3_lab.md`. | The lab steps work with a real model: kill the worker in the middle of a specialist, restart, the review completes. A real out of credit shows the pause, and `resume` continues it. |
| 7 | The function-level agent workflow and `web/app.py` starting workflows. | An upload survives a server restart. |
| 8 | Object-store checkpoints, more than one worker, workflow versioning, retention, alerts. | Two workers share one review. |

## 11. Decisions that I need from you

1. **Where does Temporal run?** Recommended: the local development server for now, then Temporal Cloud or a self-hosted server.
2. **Grain of the checkpoint.** Recommended: one activity per model turn, and one per tool batch (section 3). The alternative is to keep one activity per whole specialist and save the state in the heartbeat. That is a much smaller change, but the state is limited to the heartbeat's size and there is no per-turn history. Phase 1 serves both, so this can be decided after it.
3. **What happens at out of credit.** Recommended: pause and wait for `resume` (section 7). The alternative is a very long retry back-off, which needs no click but hides the problem.
4. **Retry or skip a failed specialist.** Recommended: the review waits for your choice. The alternative is to finish with what exists and mark the report `incomplete`.
5. **Which provider.** Anthropic, OpenRouter or both. Both are handled in phase 2, but the tests and the lab need to know which one to run.
6. **Scope of the first release.** The commit review only (recommended, phases 1 to 6), or the function-level agent too (phase 7).
7. **Where checkpoints live** in the first version: a local directory (one worker machine) or an object store from the start.

## 12. Risks

- **Determinism mistakes** are the most common problem. Mitigation: the loop logic lives in pure functions with tests, and a replay test runs on every workflow change.
- **Cost of a repeated turn.** A crash during a long model call pays for it twice. A shorter turn loses less.
- **State size and history size.** A specialist runs at most 14 steps, so history is small. The message list is not, so it goes in the store (section 5). `trim_context` already limits it.
- **Sensitive data in checkpoints and history.** See section 5. This is the main review item before phase 2 merges.
- **A changed workflow breaks open reviews.** Mitigation: `workflow.patched`, or drain running reviews before a deploy.
- **Two ways to run the agents** (the CLI and the workflow) can drift. Mitigation: both call the same step functions from phase 1. The CLI keeps a simple `while` loop and can save the state to a file, which is a cheap resume without a Temporal server.
- **The out-of-credit check depends on the provider's message text.** Mitigation: one function, one test per provider, and an unknown 400 stays non-retryable.

Sources: [Temporal workflow execution limits](https://docs.temporal.io/workflow-execution/limits), [Python activity timeouts and heartbeats](https://docs.temporal.io/develop/python/activities/timeouts), [Python error handling](https://docs.temporal.io/develop/python/failure-detection).

## Built so far

Decisions taken as the recommended defaults: local checkpoint folder, pause and wait for `resume`, a failed specialist ends the report as `incomplete`, commit review first.

| Phase | State |
|---|---|
| 1 | Done. `harness.run_agent` is `AgentContext`, `AgentState` and `step()`; `resume_agent` loops over `step`. |
| 2 | Done. `llm.is_out_of_credit` and `llm.OutOfCredits`; `reviewer/checkpoint.py` (JSON, redacted, never overwritten, hash checked). |
| 3 | Partly. The specialist activity saves a checkpoint each step, heartbeats its pointer, and continues from a pointer (from the workflow, or from a dead attempt's last heartbeat). It stays ONE activity per specialist (decision 2's smaller option), not one per model turn. `_call` reports an empty balance as `OutOfCredits`. |
| 4 | Partly. `ReviewWorkflow` pauses an agent on `OutOfCredits` (`awaiting_funds`), waits for the `resume` signal or `--pause-timeout`, and runs it again from the checkpoint. No child workflows. |
| 5 | Not started: per-finding verification (a pause during verify re-verifies everything), parallel children, `NEEDS_ATTENTION`, the shared token ceiling in the workflow. |
| 6 | Started: `resume` command, `status` shows paused agents, `FAKE_NO_CREDIT` lab aid, lab section 6. |
| 7, 8 | Not started. |

Not verified: the workflow tests (`tests/test_temporal_workflow.py`, including two new ones) need Temporal's test server, which could not be downloaded where this was built, so they were skipped. The activity, checkpoint and loop tests ran and pass. Run the workflow tests wherever the server is reachable before relying on the pause and resume path.
