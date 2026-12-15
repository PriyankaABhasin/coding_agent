# Knowledge-base sources (Chapter 8, Topic 67)

Everything the compliance specialist can cite. Accuracy and licensing matter
more than coverage: every file here was either fetched from its official
source by `scripts/fetch_sources.py` or written for this course, and every
file has a sidecar `<file>.meta.json` with its source URL, retrieval date,
version and licence. Legal text is never typed from memory.

| Folder | What | Source | Licence | Attribution required |
|---|---|---|---|---|
| `internal/` | The sample data-handling policy (copy of `policies/policy.md`) | This repo | Same as this repo | No (fictional training policy) |
| `gdpr/` | GDPR Articles 5, 6, 9, 25, 28, 30, 32, 33, 34, 35, 44, 45, 46 | Publications Office of the EU (Official Journal text, CELEX 32016R0679) | EUR-Lex reuse policy, Commission Decision 2011/833/EU | Yes: "© European Union, https://eur-lex.europa.eu/". Only the Official Journal is authentic. |
| `hipaa/` | 45 CFR 164.312, Security Rule technical safeguards | eCFR (ecfr.gov) versioner API | Public domain (US government work) | No, but say it is from the eCFR, which is not an official legal edition |
| `owasp/` | ASVS 5.0.0, sections V1.2, V1.5, V3.3, V8.2, V8.3, V13.3, V13.4, V14.1-V14.3, V16.2-V16.4 | OWASP ASVS GitHub release (flat JSON) | CC BY-SA 4.0 | Yes: "OWASP ASVS 5.0.0, OWASP Foundation, CC BY-SA 4.0", note the selection; anything derived (chunks) is shared alike |
| `soc2/` | SOC 2 Trust Services Criteria **IDs only**, with our own one-sentence summaries | Not fetched | IDs are references; summaries are ours. The criteria text is AICPA copyright | See `soc2/LICENCE-NOTE.md` |

## Refreshing or fetching for the first time

From the repo root, with network access:

```bash
python -m scripts.fetch_sources
```

or one source at a time: `python -m scripts.fetch_sources gdpr` (also
`internal`, `hipaa`, `owasp`). Then reload the database:

```bash
python -m reviewer.kb.ingest kb/sources
```

If a download fails, the script writes a file starting with `PLACEHOLDER:`
that names the URL and this command, and keeps any good copy already there.
`ingest` skips placeholders, so the rest of the knowledge base still loads.

## Notes on the sources

- **GDPR** comes from the Publications Office's content-negotiation endpoint
  (`publications.europa.eu/resource/celex/32016R0679`), the official machine
  route to the Official Journal text. EUR-Lex's own web pages challenge
  scripts, and a script must not try to get past that. This is the original
  2016 text; corrigenda are not applied.
- **HIPAA**: the script asks the eCFR for Title 45's latest issue date and
  fetches the section as of that date, so the version in the meta file is
  exact.
- **SOC 2**: never paste AICPA text into this folder.
