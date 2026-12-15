# Subprocessors

> **This is a training template, not legal advice.**

Third parties that process personal data on your behalf when this tool runs
(GDPR Article 28). Self-hosted components you run yourself (Temporal,
Langfuse, Postgres) are not subprocessors, but the cloud they run on is.

| Subprocessor | Service | Personal data processed | Location / transfer mechanism (Art. 44-46) | DPA signed | Owner |
|---|---|---|---|---|---|
| Model provider (e.g. Anthropic) | LLM API calls for review, planning, verification | Redacted source code, diffs, findings | TODO(org): region; adequacy decision or SCCs | TODO(org): date, link | TODO(org) |
| Code host (GitHub or Bitbucket) | Repository, CI runners, PR comments, check runs | Code, commit authors, redacted findings | TODO(org) | TODO(org) | TODO(org) |
| Temporal Cloud (only if used instead of self-hosting) | Workflow state and history | Workflow inputs and results (see data_map.md) | TODO(org) | TODO(org) | TODO(org) |
| Langfuse Cloud (only if used instead of self-hosting) | Trace storage and UI | Span metadata; content only if `TRACE_CONTENT=on` | TODO(org) | TODO(org) | TODO(org) |
| Cloud / hosting provider for the worker and databases | Compute and storage | Everything the worker and databases hold | TODO(org) | TODO(org) | TODO(org) |

Not subprocessors (no personal data sent): Hugging Face (model download
only), PyPI and Docker Hub (packages and images).

## Checks before adding one

- [ ] DPA in place before any personal data flows (Art. 28(3)).
- [ ] Transfer mechanism recorded for data leaving the EEA (Art. 44-46).
- [ ] Added to the record of processing (ropa_entry.md).
- [ ] Security review of the provider: TODO(org) process.
