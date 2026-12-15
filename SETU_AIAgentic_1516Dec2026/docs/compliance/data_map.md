# Data map: the AI code-review agent

> **This is a training template, not legal advice.**

What personal data can reach each part of the system. Source code is not
personal data by itself, but the code under review can contain it: names
and e-mails in fixtures, patient records in test data, author names in git
metadata, secrets. Treat every store below as possibly holding personal
data, including special-category (health) data for a clinic app.

Redaction (Chapter 7, `REDACT=1`) replaces names, e-mails, phone numbers,
patient refs and secrets with placeholders before anything leaves the
process; the rows below say what remains after redaction.

| Component | Data received | Source | Storage location / region | Retention | Contract |
|---|---|---|---|---|---|
| Reviewer CLI / worker (`reviewer/`) | Diffs and files at the reviewed commit, unredacted, in memory | Code host (git) | Runs where you deploy it: TODO(org) host and region | In memory for one review; nothing kept except below | Internal |
| Model provider API (`REVIEW_MODEL`, `PLANNER_MODEL`, `VERIFIER_MODEL`) | Prompts: redacted code, diffs, tool output, findings | Reviewer | Provider's region: TODO(org) (check your account and agreement) | Provider's API retention: TODO(org) (check your agreement; ask about zero-retention options) | TODO(org): commercial terms + DPA reference |
| Temporal (Chapter 3) | Workflow inputs and results: commit SHA, trace context, the per-review redaction key, specialist reports (findings with code evidence) | Starter and worker | TODO(org): self-hosted (where?) or Temporal Cloud (region?) | Namespace retention period: TODO(org) (set it; see retention.md) | Internal, or Temporal Cloud agreement: TODO(org) |
| Langfuse (Chapter 6) | Span metadata (names, timings, token counts, commit, model). Prompts and output only if `TRACE_CONTENT=on`, then redacted | Reviewer (OTLP) | `deploy/langfuse` on TODO(org) host/region, or Langfuse Cloud region: TODO(org) | TODO(org) (data retention setting; see retention.md) | Self-hosted: internal. Cloud: TODO(org) DPA |
| `work/spans.jsonl` | Same as Langfuse, always written, redacted | Reviewer | Local disk of the machine that ran the review | Until deleted: TODO(org) rotation | Internal |
| `work/report.json`, `.sarif` | Redacted findings with code evidence | Reviewer | Local disk; CI artifacts (Chapter 9) | CI artifact retention: TODO(org) | Code host terms: TODO(org) |
| Postgres + pgvector `kb_chunks` (Chapter 8) | Legal and policy text only. No personal data | `kb/sources` | `deploy/pgvector` on TODO(org) host | Until re-ingested | Internal |
| Postgres + pgvector `finding_memory` (demo) | Finding text and its embedding, tagged by subject | Reviewer (demo only) | Same database | Until erased; TODO(org) if used for real | Internal |
| Embedding model (sentence-transformers) | Nothing: runs locally. Hugging Face is contacted once to download the model | n/a | Local | n/a | Model licence (Apache-2.0 for all-MiniLM-L6-v2): TODO(org) confirm |
| Code host (GitHub / Bitbucket, Chapter 9) | PR comments, check runs, Code Insights reports with redacted findings | Reviewer in CI | Code host region: TODO(org) | Lifetime of the PR: TODO(org) | TODO(org): code host agreement |

## TODO(org)

- [ ] Name the controller (your legal entity) and the owner of this tool.
- [ ] Fill every region, retention and contract cell above.
- [ ] Decide whether `TRACE_CONTENT=on` is ever allowed outside a lab.
