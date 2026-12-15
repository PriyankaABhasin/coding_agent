# Retention and erasure

> **This is a training template, not legal advice.**

How long each store keeps data, who decides, and how a subject's data is
erased before then. The sample internal policy (RET-1) says logs and traces
are kept for at most 30 days; the defaults below follow it where the course
stack lets you set a period.

| Store | Holds | Retention | How it is enforced | Erasure for one subject |
|---|---|---|---|---|
| `work/spans.jsonl` | Span metadata (redacted) | 30 days (RET-1): TODO(org) confirm | TODO(org): rotate with a cron job or logrotate | `scripts/erase_subject.py --tag` removes the subject's traces |
| Langfuse | Same spans, plus scores | 30 days: TODO(org) | Langfuse data-retention setting per project: TODO(org) set it | Same script, `DELETE /api/public/traces` (asynchronous: verify later) |
| Temporal history | Workflow inputs and results, including the redaction key | TODO(org): namespace retention period (e.g. 7 days after close) | Namespace retention setting | Same script runs `temporal workflow delete` for recorded workflow IDs |
| `finding_memory` (pgvector) | Past findings and embeddings | TODO(org) | TODO(org) scheduled delete | Same script deletes rows by `subject_tag` |
| `kb_chunks` (pgvector) | Legal and policy text only | Until re-ingested | `reviewer.kb.ingest` replaces it | Not applicable: no personal data |
| `work/report.json`, `.sarif`, CI artifacts | Redacted findings | TODO(org): CI artifact retention (code host setting) | Code host setting | Delete the artifact / PR comment by hand: TODO(org) process |
| Model provider | Prompts and outputs | TODO(org): per your agreement | Provider | Request through the provider: TODO(org) process |

## How erasure finds a subject

A review run with `--subject TAG` (`reviewer/subjects.py`) puts the tag on
its root span and records its trace and workflow IDs in
`work/subjects.jsonl`. `scripts/erase_subject.py --tag TAG` deletes from
every store, verifies each one, and prints a per-store report. Anything
stored without a tag is reached only by the retention periods above.

## TODO(org)

- [ ] Confirm each period with the data owner and the DPO.
- [ ] Schedule the rotation jobs and record where they run.
- [ ] Decide who may run `erase_subject.py` and where its reports are kept.
