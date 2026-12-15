# Chapter 3 demos

No API key needed. d01 and d03 need a Temporal dev server
(`temporal server start-dev`); d02 uses the test server the SDK downloads on
first use. Each docstring says exactly what to run in which terminal.

| Demo | Topic | Shows |
|------|-------|-------|
| `python -m demos.ch3.d01_replay_basics worker` / `start` | 26 | Three 8-second activities. Kill the worker during activity 2 and restart it: activity 1 is not run again, activity 2 restarts with attempt=2. |
| `python -m demos.ch3.d02_nondeterminism` | 28 | A workflow branching on `random.randint` fails replay with a NondeterminismError; the `workflow.random()` version replays cleanly. |
| `python -m demos.ch3.d03_retry_backoff` | 30 | An activity failing 3 times, with timestamps showing the 2 s, 4 s, 8 s backoff. |

The full lab is [docs/ch3_lab.md](../../docs/ch3_lab.md).
