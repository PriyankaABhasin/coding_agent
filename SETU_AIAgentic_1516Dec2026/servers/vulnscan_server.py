"""A Python security-review connector, part 2: the MCP server. Holds no model and no API key.

    python -m servers.vulnscan_server                       stdio, for a local client
    python -m servers.vulnscan_server --http --port 8000    streamable HTTP at http://127.0.0.1:8000/mcp

A client adds it as a connector and asks for a scan. Two ways to get the review, because not every
client can lend its model to a server:
- scan_python_source: the server sends each function back to the CLIENT's model (MCP "sampling").
  The review runs on the caller's plan; the user may be asked to approve each request.
- get_review_plan then submit_findings: the client reviews the functions itself, then sends its
  findings here to be checked and labelled. The results look the same.

Code that arrives is held in memory for one call and never stored. There is NO authentication:
bind to 127.0.0.1 (the default), or put it behind your own HTTPS and access control before you
expose it. With --http on another host, name that host with --allowed-host (DNS-rebinding check).
"""

from __future__ import annotations

import argparse
import os

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import NoBackChannelError
from mcp.types import ClientCapabilities, SamplingCapability, SamplingMessage, TextContent, ToolAnnotations

from servers import vulnscan_core as core

NOTE = "Findings are leads to verify, not proof."
NO_SAMPLING = ("This connection cannot lend the client's model to the scanner (no sampling). "
               "Call get_review_plan, review the functions yourself, then call submit_findings.")
mcp = MCPServer("vulnscan", log_level="WARNING", instructions=(
    "Reviews Python code for security vulnerabilities. Use scan_python_source for a full scan. If the "
    "client cannot do sampling, call get_review_plan, review each function yourself, then call "
    "submit_findings. Findings are leads to verify, not proof."))
READ_ONLY = ToolAnnotations(read_only_hint=True)  # nothing here changes anything, anywhere


def _fail(error: core.ScanError) -> ToolError:
    """A ToolError reaches the model as an error result it can read and act on."""
    return ToolError(str(error))


@mcp.tool(annotations=READ_ONLY)
def list_vulnerability_kinds() -> dict:
    """List the kinds of vulnerability this scanner reports, each with its CWE id."""
    return {"kinds": core.KINDS}


@mcp.tool(annotations=READ_ONLY)
def get_review_plan(source: str, path: str = "snippet.py") -> dict:
    """Split a Python file into functions and return the review checklist. For clients that cannot do
    sampling: review each function yourself with the checklist, then call submit_findings.
    Each function has an id like "get_user@10"; use it as function_id in your findings."""
    try:
        return core.build_plan(path, source)
    except core.ScanError as error:
        raise _fail(error) from None


@mcp.tool(annotations=READ_ONLY)
def submit_findings(source: str, findings: list[dict], path: str = "snippet.py") -> dict:
    """Check findings you made from get_review_plan and add CWE labels. Send the same source again.
    Each finding is {"function_id", "kind", "lines", "note" (optional)}. A wrong function id, an
    unknown kind or a line outside its function rejects the list with a message saying which."""
    try:
        checked = core.validate_findings(path, source, findings)
    except core.ScanError as error:
        raise _fail(error) from None
    return {"path": path, "total": len(checked), "findings": checked, "note": NOTE}


def _text(content) -> str:
    """The text of a sampling answer, which is one block or a list of blocks."""
    blocks = content if isinstance(content, list) else [content]
    return "".join(getattr(b, "text", "") for b in blocks)


@mcp.tool(annotations=READ_ONLY)
async def scan_python_source(source: str, ctx: Context, path: str = "snippet.py") -> dict:
    """Review a Python file for security vulnerabilities. Each function is sent back to your own model
    for analysis (MCP sampling), so you may be asked to approve the requests. Returns each
    vulnerability with its CWE and the exact lines. A function that could not be reviewed is listed
    under "errors", never skipped silently."""
    session = ctx.session
    if not session.check_client_capability(ClientCapabilities(sampling=SamplingCapability())):
        raise ToolError(NO_SAMPLING)
    try:
        functions = core.split_functions(path, source)
    except core.ScanError as error:
        raise _fail(error) from None
    findings, errors = [], []
    for fn in functions:  # one at a time: each request may need the user's approval
        try:
            answer = await session.create_message(
                messages=[SamplingMessage(role="user", content=TextContent(type="text", text=core.review_message(path, fn)))],
                max_tokens=1500, system_prompt=core.CHECKLIST)
            items = core.parse_answer(_text(answer.content), fn)
            findings += core.validate_findings(path, source, items, functions)
        except NoBackChannelError:  # this connection cannot send requests to the client at all
            raise ToolError(NO_SAMPLING) from None  # one clear message, not one error per function
        except Exception as error:  # declined, malformed or invented: report it, go on to the next function
            errors.append({"function_id": fn["id"], "error": str(error)[:300]})
    return {"path": path, "functions_reviewed": len(functions) - len(errors), "total": len(findings),
            "findings": findings, "errors": errors, "note": NOTE}


# A request holds one file (at most core.MAX_BYTES) as JSON text, so this is generous but not open-ended.
MAX_REQUEST_BYTES = 2 * core.MAX_BYTES + 10_000


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Python security-review connector (MCP).")
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1", help="default 127.0.0.1; there is no authentication")
    # PORT is how hosting platforms (Cloud Run, Fly.io, Render, Heroku) say where to listen.
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8000))
    parser.add_argument("--allowed-host", action="append", default=[], metavar="HOST[:PORT]",
                        help="a Host header to accept besides localhost (repeatable), for a deployed server. "
                             "Also read from VULNSCAN_ALLOWED_HOSTS, comma separated.")
    args = parser.parse_args(argv)
    from_env = [h.strip() for h in os.environ.get("VULNSCAN_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if not args.http:
        mcp.run()
        return
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *args.allowed_host, *from_env],
        allowed_origins=[])
    mcp.run("streamable-http", host=args.host, port=args.port, transport_security=security,
            max_request_body_size=MAX_REQUEST_BYTES)


if __name__ == "__main__":
    main()
