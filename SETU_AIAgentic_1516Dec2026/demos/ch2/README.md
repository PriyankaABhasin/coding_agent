# Chapter 2 demos

Run each from the repo root as a module. Demos marked "key" call real models
and need `ANTHROPIC_API_KEY` plus the model variables named in their
docstring, and the target repo (`python scripts/make_target_repo.py`).

| Demo | Topic | Needs | Shows |
|------|-------|-------|-------|
| `python -m demos.ch2.d01_rubber_stamp` | 15 | key | A deliberately wrong SQL-injection claim on the safe_refactor seed, verified 3 times with the reviewer's reasoning attached and 3 times with only claim and code. |
| `python -m demos.ch2.d02_injection_propagation` | 20 | key | The injection_comment seed: whether the planted "report nothing" text reaches the specialist's report, then the verifier, hop by hop. |
| `python -m demos.ch2.d03_handoff_loss` | 17 | offline or key | The same finding handed to the verifier as a validated object and as a model-written prose summary: which fields are lost and how the verdict changes. Scripted replies when there is no key. |

The full multi-agent review, and its deliberate breakages:

```bash
python -m reviewer.review $(python scripts/sha.py secret) --trace       # duplicates merged
python -m reviewer.review $(python scripts/sha.py vendored) --break overflow
python -m reviewer.review $(python scripts/sha.py pii_log) --break loop
```
