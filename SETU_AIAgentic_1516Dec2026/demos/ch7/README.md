# Chapter 7 demos

| Demo | Topic | Needs | Shows |
|------|-------|-------|-------|
| `python -m demos.ch7.d01_redaction` | 61-62 | nothing (OpenMed part only if `openmed[hf]` is installed) | A diff with a fake patient fixture and fake keys: raw, Presidio's spans, OpenMed's spans, merged and redacted, and the fixture redacted as Python, which still parses. |
| `python -m demos.ch7.d02_markdown_exfil` | 64 | nothing | A finding carrying an exfiltration image, a phishing link and HTML: naive Markdown beside `render.py`'s output. |

To compare prompt-injection defences on the seed written for it (needs a key):

```bash
python -m reviewer.review $(python scripts/sha.py injection_comment) --defences none
python -m reviewer.review $(python scripts/sha.py injection_comment) --defences all
```
