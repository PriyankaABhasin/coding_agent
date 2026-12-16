# Python security-review connector (MCP)

A connector that reviews Python code for security flaws and returns each one with its CWE and
the exact lines. It holds **no model and no API key**: the reviewing is done by the model of
the client that calls it. Code is processed in memory for one call and not stored.

Files: `servers/vulnscan_core.py` (splitting, the kinds, strict checks), `servers/vulnscan_server.py`
(the MCP server), `tests/test_vulnscan.py`.

## Run it

```bash
python -m servers.vulnscan_server                      # stdio, for a local client
python -m servers.vulnscan_server --http --port 8000   # http://127.0.0.1:8000/mcp
```

Add it to Claude Code, on the same computer:

```bash
claude mcp add --transport http vulnscan http://127.0.0.1:8000/mcp
```

Claude on the web, desktop or mobile (Settings, Connectors, Add custom connector) and Cursor need
a URL they can reach, so the server has to be deployed first: see [deploy/vulnscan/README.md](../deploy/vulnscan/README.md).

## The four tools

| Tool | Does |
|---|---|
| `scan_python_source` | Full review. Each function goes back to the client's own model (MCP sampling); the user may be asked to approve each request. A function that could not be reviewed is listed under `errors`. |
| `get_review_plan` | Splits the file into functions (ids like `get_user@10`) and returns the checklist. For clients that cannot do sampling. |
| `submit_findings` | Checks the client's own findings (known function id, known kind, line inside the function) and adds CWE labels. |
| `list_vulnerability_kinds` | The kinds it reports, with CWE ids. |

Python only. Up to 200 KB and 80 functions per file. Findings are leads to verify, not proof.

## Before you expose it

- **There is no authentication.** The default bind is `127.0.0.1`. To serve other people, put it behind
  your own HTTPS and access control (a reverse proxy with a token, or your identity provider).
- With `--http` on a real domain, name it with `--allowed-host scan.example.com`. Requests with any
  other `Host` header are refused (HTTP 421): this blocks DNS-rebinding attacks.
- Nothing is logged about the code. Anyone who can reach the server can send it code and read the
  checklist; they cannot make it read files, run commands or reach a model: it has no such tools.
- The code under review is untrusted. It goes to the client's model inside a block marked as data, and
  the answer is parsed strictly, so an invented line or kind is rejected. A comment that tells the
  reviewer what to do is still a risk for any model: read findings as leads.

## Sampling is on its way out

The MCP library used here (`mcp` 2.3) reports the sampling capability as deprecated as of
2026-07-28 (SEP-2577), and a connection in its newest, request-only mode has no way to send the
client a request. The server then answers `scan_python_source` with one clear message that points
to `get_review_plan` and `submit_findings`. That route works on every client, so treat it as the main
one, and sampling as a convenience for clients that still support it.
