# Record of processing activities: entry for the AI code-review agent

> **This is a training template, not legal advice.**

The fields of GDPR Article 30(1) (controller's record). If you are a
processor for a client, Article 30(2) lists a shorter set.

| Field (Art. 30(1)) | Entry |
|---|---|
| (a) Name and contact details of the controller (and joint controller, representative, DPO) | TODO(org) |
| (b) Purposes of the processing | Automated security and compliance review of source code changes before merge |
| (c) Categories of data subjects | Developers (commit authors, reviewers); people whose data appears in code, fixtures or test data under review (for the clinic app: patients, staff) |
| (c) Categories of personal data | Names, e-mail addresses, usernames in commits; any personal data embedded in code, possibly including health data (special category) |
| (d) Categories of recipients | Model provider; code host; Temporal Cloud / Langfuse Cloud if used (see subprocessors.md) |
| (e) Transfers to a third country, and safeguards | TODO(org): per subprocessor, with the Art. 45/46 mechanism |
| (f) Envisaged time limits for erasure | See retention.md: TODO(org) confirm each period |
| (g) General description of technical and organisational security measures (Art. 32(1)) | Redaction before model calls and in traces; read-only tools with allow-lists; prompt-injection defences; secrets from the environment; access control to Temporal, Langfuse and databases: TODO(org) |

Lawful basis (Art. 6, and Art. 9 if special-category data is processed):
TODO(org). Not an Article 30 field, but you will need it here.

Last reviewed: TODO(org). Owner: TODO(org).
