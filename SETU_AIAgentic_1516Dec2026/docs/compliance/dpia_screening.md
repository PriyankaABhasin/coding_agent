# DPIA screening: AI code-review agent

> **This is a training template, not legal advice.**

GDPR Article 35 requires a data protection impact assessment when
processing is likely to result in a high risk. This screening decides
whether a full DPIA is needed. Answers pre-filled for the course stack;
`TODO(org)` where only you can answer.

## 1. Nature, scope and purpose

- **Purpose:** automated review of code changes for security and compliance
  problems before they are merged.
- **Nature:** code and diffs are sent to an LLM; findings are stored,
  traced and posted to pull requests.
- **Scope:** which repositories, how many reviews a day, which teams:
  TODO(org).
- **Do repositories under review contain real personal data** (fixtures,
  dumps, logs, test databases)? TODO(org). The course's clinic app does.

## 2. Necessity and proportionality

- Could the purpose be met with less data? Redaction (Chapter 7) removes
  names, contacts, patient refs and secrets before the model call.
- Is content tracing off by default? Yes (`TRACE_CONTENT=off`).
- Is the review limited to the diff and the files it needs? Yes: tools read
  only the reviewed commit, with output caps.

## 3. Data categories (including special-category)

- Personal data that may appear in code: names, e-mails, phone numbers,
  identifiers, commit author names.
- **Special-category data (Art. 9):** health data in a clinic app's
  fixtures, test data or logs. If yes, a DPIA is very likely required:
  TODO(org).
- Secrets (not personal data, but high impact): redacted.

## 4. Processors and contracts

- See subprocessors.md. DPAs in place for every one? TODO(org).

## 5. Transfers outside the EEA

- Model provider region and transfer mechanism: TODO(org).
- Code host and any cloud services: TODO(org).

## 6. Retention and data-subject rights

- Retention per store: retention.md.
- Erasure: `scripts/erase_subject.py --tag` deletes a subject's tagged
  traces, memory rows and workflow histories. Untagged data is found only by
  retention expiry: TODO(org) accept or change.
- Access requests: TODO(org) process.

## 7. Security

- Read-only tools, allow-lists, prompt-injection defences (Chapters 1, 4, 7).
- Secrets from environment / secrets manager; local services bound to
  127.0.0.1 in the lab.
- Production hardening (Chapter 9): TODO(org) network egress rules, access
  control to Temporal and Langfuse.

## 8. Risks

| Risk | Likelihood | Severity | Mitigation | Residual |
|---|---|---|---|---|
| Personal data in code reaches the model provider | Medium | Medium-High | Redaction; DPA; region choice | TODO(org) |
| Trace store keeps personal data longer than needed | Medium | Medium | Content tracing off; retention limits; erasure script | TODO(org) |
| Prompt injection makes the reviewer approve bad code | Medium | High | Delimiting, detection, verifier, scanner cross-check, human gate | TODO(org) |
| Workflow history holds the redaction key and findings | High (by design) | Medium | Restrict access to Temporal; namespace retention | TODO(org) |

## Outcome

- [ ] Full DPIA required? TODO(org): yes / no, and why.
- Reviewed by: TODO(org). Date: TODO(org).
