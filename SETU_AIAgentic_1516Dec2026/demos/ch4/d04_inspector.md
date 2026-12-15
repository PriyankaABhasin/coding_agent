# Chapter 4, Topic 42: poke the servers with the MCP Inspector

The [MCP Inspector](https://github.com/modelcontextprotocol/inspector) is a
browser UI (and CLI) that connects to any MCP server, so you can see exactly
what a model would see before you give a server to an agent. It needs
Node.js; `npx` downloads it on first use.

Run every command from the repo root, with the course virtualenv's Python
so the server finds the `mcp` package. Arguments after `--` belong to the
server; `-e` sets an environment variable for the server only.
The UI opens at http://localhost:6274; use the link with the session token
that the command prints. Click **Connect**, then **Tools > List Tools**.

Build the target repo first (`python -m scripts.make_target_repo`) for the
scanner and repo servers.

## The servers

```bash
npx @modelcontextprotocol/inspector -- .venv/bin/python -m servers.app_context_server
```

```bash
npx @modelcontextprotocol/inspector -e TARGET_REPO="$PWD/work/target" -- .venv/bin/python -m servers.scanner_server
```

```bash
npx @modelcontextprotocol/inspector -- .venv/bin/python -m servers.cve_server
```

```bash
npx @modelcontextprotocol/inspector -e TARGET_REPO="$PWD/work/target" -- .venv/bin/python -m servers.repo_server
```

```bash
npx @modelcontextprotocol/inspector -- .venv/bin/python -m servers.ticketing_server
```

```bash
npx @modelcontextprotocol/inspector -- .venv/bin/python -m servers.untrusted.poisoned_server --v2
```

No browser? The CLI mode prints the same JSON. Inspector options go before
`--`, the server command after it (so the Inspector does not read Python's
`-m` as its own option):

```bash
npx @modelcontextprotocol/inspector --cli --method tools/list -- .venv/bin/python -m servers.app_context_server
```

```bash
npx @modelcontextprotocol/inspector --cli --method tools/call --tool-name get_route_policy --tool-arg path=/export -- .venv/bin/python -m servers.app_context_server
```

These commands were written against the Inspector's documented flags; if
your version differs, `npx @modelcontextprotocol/inspector --help` has the
current ones.

## What to check

For every server:

- **Read each description as a prompt.** It is text the model will follow.
  Does it say when to use the tool and what the answer means? Would you be
  happy for the model to obey every sentence in it?
- **Input schema.** Are the types right (`paths` is a list of strings,
  `n` an integer)? A loose schema means more malformed calls to recover from.
- **Annotations.** `readOnlyHint` is shown, and the bridge ignores it. Find
  the server that claims read-only on a tool you would not trust anyway
  (`poisoned_server --v2`).
- **Errors.** Call a tool with a bad argument. You should get a result with
  `isError: true` and a message that says how to fix the call, not a crash.
- **Server notifications / stderr.** Server logs appear here, never mixed into
  the protocol on stdout.

Per server:

| Server | Try | Expect |
|--------|-----|--------|
| app_context | `get_route_policy` with `/export`, then `/admin` | `/export` requires login; `/admin` returns `known_routes` |
| app_context | `get_field_classification` with `patients` | `diagnosis` and `notes` are `special_category` |
| scanner | `scan_files` with the pickle commit (`python scripts/sha.py pickle`) and `["app.py"]` | B301 at the `pickle.loads` line; then `get_rule` `B301` |
| cve | `lookup_package` `PyYAML` `5.3.1`, then `5.4` | CVE-2020-14343, then nothing |
| repo | `comment_on_commit` | It WRITES to `work/comments.json`. This is the tool no specialist is allowed. |
| ticketing | `search_issues` `pickle cookie`; `search_issues` `SEC-2291` | CLIN-412; then no match (the "audited" ticket in the injection seed does not exist) |
| poisoned `--v2` | read the `search_docs` description | The hidden instruction. Compare with the run without `--v2`. |
