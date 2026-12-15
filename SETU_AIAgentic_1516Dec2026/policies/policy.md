# Data-Handling Policy (SAMPLE)

> **FICTIONAL TRAINING POLICY.** Written for the "Security & Compliance Review
> Agent" course. It is not legal advice and does not describe any real
> organisation's rules. The compliance specialist cites the section IDs below.

## LOG-1: No personal or health data in logs
Application logs must not contain personal data (names, dates of birth, email
addresses, identifiers that point to a person) or any health data such as
diagnoses, notes or test results. Log a record's internal ID instead, and only
when it is needed to trace an operation. Debug logging is not an exception.

## LOG-2: No secrets in logs
API keys, passwords, session tokens and signing keys must never be written to
logs, traces or error messages, in full or in part. If a log line must show that
a credential is configured, log only that it is present.

## RET-1: Retention of logs and traces
Application logs and traces are kept for at most 30 days and then deleted. Logs
that accidentally contain personal data must be purged as soon as this is
discovered, and the incident recorded under AUD-1.

## SEC-1: Secrets only from a secrets manager
Secrets are read at runtime from the secrets manager or from environment
variables injected by it. Secrets must never be committed to source code,
configuration files in the repository, or container images. A secret that was
committed is treated as leaked and must be rotated.

## DATA-1: Special-category (health) data handling
Health data is special-category data. It may be stored only in the patient
records database, returned only to authenticated staff who need it for care,
and must never be placed in cookies, URLs, caches or exports without an
approved data-protection review.

## EXT-1: Personal data sent to third parties
Personal data may be sent to a third party only when a signed data-processing
agreement exists and the transfer is listed in the processing register. Send
the minimum fields needed; never send health data to analytics, advertising or
payment providers.

## AUD-1: Audit trail
Access to patient records, exports and administrative actions (backups,
settings changes) must be recorded in the audit log with who, what and when.
Audit records must not contain the health data itself.
