# Production readiness checklist (Chapter 9, Topic 91)

One line per item. Fill in **owner** and **status** (todo / in progress /
done / n.a.) for your deployment; the **evidence** column says what proves
it: a file to read or a command whose output shows it. "Done" without
evidence is not done.

## 1. Agent and harness

| Item | Chapter | Evidence (link or command) | Owner | Status |
|---|---|---|---|---|
| Every run ends in a named stop reason, and incomplete runs never pass | 1 | [reviewer/harness.py](../reviewer/harness.py); `pytest tests/test_harness.py` | | |
| Tools are read-only and bound to the reviewed commit or range | 1, 9 | [reviewer/tools.py](../reviewer/tools.py); `pytest tests/test_tools.py tests/test_ci_range.py` | | |
| Step, token and review-level budgets are set | 1, 2 | `Budget` in [harness.py](../reviewer/harness.py), `REVIEW_TOKEN_CEILING` in [review.py](../reviewer/review.py) | | |
| Loop and cycle detection on; context guard on | 2 | `pytest tests/test_harness.py -k "loop or cycle or context"` | | |
| Reports are validated against the code; one repair attempt | 1, 5 | [reviewer/schema.py](../reviewer/schema.py), [checker.py](../reviewer/checker.py) | | |
| Independent verifier; uncertain findings go to a human | 2 | [reviewer/verifier.py](../reviewer/verifier.py) | | |
| MCP tools allow-listed and pinned | 4 | [reviewer/mcp_bridge.py](../reviewer/mcp_bridge.py), [mcp_pins.py](../reviewer/mcp_pins.py); `servers/pins.json` reviewed | | |
| Prompt-injection defences at `all` | 7 | `python -m reviewer.review <sha> --defences all`; `pytest tests/test_injection.py` | | |
| Compliance findings cite only retrieved controls | 8 | [reviewer/kb/cite.py](../reviewer/kb/cite.py); `python -m demos.ch8.d02_citation_check` | | |

## 2. Durability and integration

| Item | Chapter | Evidence (link or command) | Owner | Status |
|---|---|---|---|---|
| Reviews run as Temporal workflows; a worker crash resumes, not restarts | 3 | [docs/ch3_lab.md](ch3_lab.md) section 2 | | |
| Retry policy with backoff; non-retryable errors fail fast | 3 | `RETRY` in [workflow.py](../reviewer/temporal/workflow.py) | | |
| High and critical findings wait for a human; silence blocks | 3 | `wait_for_approval` in [workflow.py](../reviewer/temporal/workflow.py) | | |
| Workflow changes use `workflow.patched` and are replay-tested | 9 | [docs/deploy.md](deploy.md#workflow-versioning-changing-reviewworkflow-safely) | | |
| PRs reviewed from the merge base; tags from the previous tag | 9 | [reviewer/ci/run.py](../reviewer/ci/run.py); `pytest tests/test_ci_range.py` | | |
| One PR comment, updated in place; check run with annotations | 9 | [reviewer/ci/github.py](../reviewer/ci/github.py); `pytest tests/test_ci_github.py` | | |
| Bitbucket Code Insights report and annotations | 9 | [reviewer/ci/bitbucket.py](../reviewer/ci/bitbucket.py); `pytest tests/test_ci_bitbucket.py` | | |
| Gate required by branch protection on main | 9 | GitHub: Settings > Branches; Bitbucket: Branch restrictions (screenshot) | | |
| Workflow uses `pull_request`, never `pull_request_target`; explicit permissions | 9 | [ci/github/review.yml](../ci/github/review.yml); `pytest tests/test_ci_files.py` | | |
| Pre-commit secret and Bandit checks installed for developers | 9 | [ci/pre-commit/.pre-commit-config.yaml](../ci/pre-commit/.pre-commit-config.yaml); `pre-commit run --all-files` | | |

## 3. Quality and visibility

| Item | Chapter | Evidence (link or command) | Owner | Status |
|---|---|---|---|---|
| Scored against the seeded answer key; recall and precision recorded | 0, 2 | `python scripts/score.py work/report.json <seed>`; `python scripts/score_all.py` | | |
| Negative controls stay clean (safe_refactor, patient_ref) | 0, 7 | PR from `seed/safe_refactor` passes the gate | | |
| Scanner signals and SARIF in code scanning | 5, 9 | [reviewer/sarif.py](../reviewer/sarif.py); the code-scanning tab after a PR | | |
| Every review is one trace; trace id in the report | 6 | `python -m scripts.cost_report`; Langfuse trace URL | | |
| Model prices filled in; cost per review known | 6 | [config/pricing.json](../config/pricing.json); `python -m scripts.cost_report` | | |
| Human feedback recorded on traces | 6 | `python -m demos.ch6.d01_feedback` | | |
| Gate decisions are deterministic and fully tested | 9 | `python -m demos.ch9.d01_gate_matrix`; `pytest tests/test_gate.py` | | |
| Every accept-risk override is listed with who and why | 9 | `work/gate.json`; the PR comment's gate section | | |

## 4. Data protection

| Item | Chapter | Evidence (link or command) | Owner | Status |
|---|---|---|---|---|
| Redaction on (`REDACT=1`) at every choke point | 7 | `pytest tests/test_leaks.py` | | |
| Content tracing off outside the lab (`TRACE_CONTENT=off`) | 6, 7 | `.env` in each environment | | |
| Reports rendered safely before posting | 7 | [reviewer/render.py](../reviewer/render.py); `python -m demos.ch7.d02_markdown_exfil` | | |
| Data map, subprocessors and RoPA entry filled in | 8 | [docs/compliance/](compliance/README.md): no `TODO(org)` left | | |
| DPIA screening decided and signed | 8 | [docs/compliance/dpia_screening.md](compliance/dpia_screening.md) "Outcome" | | |
| Retention periods set in every store | 8 | [docs/compliance/retention.md](compliance/retention.md); Temporal namespace and Langfuse settings | | |
| Erasure tested end to end | 8 | `python -m demos.ch8.d03_erasure`; `python -m scripts.erase_subject --tag <tag> --dry-run` | | |
| Worker egress limited to the listed hosts | 9 | [docs/deploy.md](deploy.md#egress-the-hosts-the-worker-needs); the test command there | | |
| Secrets only from secret stores; none in images or repos | 7, 9 | `.dockerignore`; `gitleaks git` on the repo | | |

## 5. Release

| Item | Chapter | Evidence (link or command) | Owner | Status |
|---|---|---|---|---|
| Reviewer pinned to a tag in CI; upgrades are deliberate | 9 | `COURSE_REF` in [ci/github/review.yml](../ci/github/review.yml) | | |
| Actions pinned by commit SHA; hook versions pinned | 9 | [ci/github/review.yml](../ci/github/review.yml), [.pre-commit-config.yaml](../ci/pre-commit/.pre-commit-config.yaml) | | |
| Image built from a digest-pinned base and a hashed lockfile | 9 | [Dockerfile](../Dockerfile), [requirements.lock](../requirements.lock) | | |
| Image runs non-root with a read-only root filesystem | 9 | `docker compose ... up`; `docker inspect` shows `ReadonlyRootfs: true` | | |
| Offline test suite green on the release commit | all | `pytest -q` (CI: `.github/workflows/tests.yml`) | | |
| Model names come only from environment variables | all | `grep -rn "claude-" reviewer/` finds nothing | | |
| Rollback plan: previous image tag and reviewer tag known | 9 | release notes | | |
| Runbook: what to do when the gate blocks a release by mistake | 9 | override procedure in [config/gate.yaml](../config/gate.yaml) | | |
