# Chapter 3 lab: a durable review with Temporal

You will run the multi-agent review as a Temporal workflow, kill the worker in
the middle of a review, watch it resume without redoing finished work, answer
an approval request, and watch retries absorb rate limits.

## Before you start

- Chapters 0-2 set up: `.venv` active, `pip install -r requirements.txt`,
  `.env` filled in (`ANTHROPIC_API_KEY`, `REVIEW_MODEL`, `PLANNER_MODEL`,
  `VERIFIER_MODEL`), and `python scripts/make_target_repo.py` run.
- The Temporal CLI, which includes a local dev server:
  `brew install temporal` on macOS, or see https://docs.temporal.io/cli for
  Linux and Windows. Check with `temporal --version`.
- Three terminals, all in the repo root with the venv active.

## 1. Start the server, the worker, and a review

Terminal 1, the Temporal dev server (the web UI is at http://localhost:8233):

```bash
temporal server start-dev
```

Terminal 2, the worker (runs the workflow and the model calls):

```bash
python -m reviewer.temporal.worker
```

Terminal 3, start a review of the `pii_log` seed with a 2-minute approval window:

```bash
python -m reviewer.temporal.start $(python scripts/sha.py pii_log) --approval-timeout 2m
```

The workflow id is `review-<full sha>`. Open it in the web UI and keep it open.

## 2. Kill the worker mid-review, then restart it

While the specialists are running (terminal 2 shows model activity, the UI
shows `specialist_activity` started), press **Ctrl-C in terminal 2**. The
worker exits at once, like a crash, abandoning the model calls in flight. Then:

```bash
python -m reviewer.temporal.worker
```

What to look for in the UI's event history:
- `plan_activity` completed once and is **not** run again; its result is in
  the history.
- The interrupted specialist activity starts again with a higher attempt
  number after the heartbeat timeout (30 s) notices the dead worker.
- Terminal 3 is still waiting, and still gets one result at the end.

## 3. Query the status

In a fourth terminal (or terminal 1 after stopping nothing):

```bash
python -m reviewer.temporal.status $(python scripts/sha.py pii_log)
```

It moves through `planning`, `reviewing`, `verifying`, and, because `pii_log`
should produce a high-severity finding, `awaiting_approval`.

## 4. Answer the approval request

Within the 2 minutes:

```bash
python -m reviewer.temporal.signal $(python scripts/sha.py pii_log) block --by "your name" --note "health data in logs"
```

Terminal 3 prints the report with `"approval": {"decision": "block", "by": ...}`.
Try `accept_risk` on another run. Then start one more review and send
**nothing**: after 2 minutes the report records
`{"decision": "block", "by": "timeout"}`. Silence never approves.

(Starting the same commit again while a run is still going is refused,
because the workflow id is fixed per commit. Wait for the first run to finish.)

## 5. Rate limits and retries

`FAKE_RATE_LIMITS` is a **lab aid**: it makes each specialist activity fail
its first N attempts with a retryable `SimulatedRateLimit`. Stop the worker
and restart it with:

```bash
FAKE_RATE_LIMITS=2 python -m reviewer.temporal.worker
```

Start a review (step 1, terminal 3). In the UI each specialist activity shows
attempts 1 and 2 failing and attempt 3 succeeding, about 2 s and then 4 s
apart (the workflow's RetryPolicy: 2 s initial interval, coefficient 2.0,
60 s cap, 6 attempts). The model was called only on the attempt that
succeeded. Restart the worker without the variable when you are done.

A bad API key or a malformed request is different: activities raise those as
non-retryable errors, so the workflow fails the specialist at once instead
of retrying six times. Try it with a wrong `ANTHROPIC_API_KEY`.

## 6. Running out of credit (pause and resume)

An empty balance is not a failure: a top-up fixes it. The review pauses, keeps every
agent's checkpoint, and continues from it when you say so.
`FAKE_NO_CREDIT` is a **lab aid**: it makes each specialist report an empty balance right
after its Nth checkpoint, once. Restart the worker with:

```bash
FAKE_NO_CREDIT=1 python -m reviewer.temporal.worker
```

Start a review (step 1, terminal 3), then:

```bash
python -m reviewer.temporal.status $(python scripts/sha.py pii_log)
```

It shows `awaiting_funds` and which agents are waiting. Restart the worker **without** the
variable (that stands for the top-up), then:

```bash
python -m reviewer.temporal.resume $(python scripts/sha.py pii_log)
```

In the UI each paused specialist's activity ends with `OutOfCredits`, and the next one
starts with the checkpoint as its input: the model is called only for the steps not done
before. Checkpoints are files under `work/runs/<workflow id>/<agent>/`. With no `resume`
before `--pause-timeout` (default 24h) the report is `incomplete`, and says which checkpoint
was kept. The design is in [TEMPORAL_PLAN.md](TEMPORAL_PLAN.md).

## Demos for this chapter

See [demos/ch3/README.md](../demos/ch3/README.md): replay after a crash,
non-determinism, and retry backoff, all without an API key.
