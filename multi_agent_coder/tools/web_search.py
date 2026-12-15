"""web_search tool: a Claude model with Anthropic's server-side web search tool.

Why an LLM: the search runs on Anthropic's side and Claude reads the results and
writes a cited answer, so our agents get a short sourced summary instead of raw
result pages. Pick the model with MAC_SEARCH_MODEL.
"""
from __future__ import annotations

import os
from typing import Any

from tools.base import Tool, ToolError

SEARCH_MODEL = os.environ.get("MAC_SEARCH_MODEL", "claude-opus-5-5")
WEB_SEARCH_TOOL = "web_search_20260318"  # requires Claude 4.6+; older models need web_search_20250305
MAX_CONTINUATIONS = 3  # pause_turn resumes before we give up

DESCRIPTION = """Search the live web and return a short, sourced answer plus a numbered list of source URLs.

Use it for facts that may have changed or that you cannot know: market and competitor information, pricing, regulations and compliance rules, current API/library documentation, industry standards. Do NOT use it for things already in the workspace (use `read`) or for general knowledge.
- Write `query` as a specific question or search phrase, not a whole task. One topic per call; make several calls for several topics.
- `allowed_domains` limits results to those sites (e.g. official docs); `blocked_domains` excludes sites. Use at most one of the two.
- Results are a model's summary of what it found, with sources: cite the URLs when you rely on them, and say so if the search found nothing."""

SYSTEM = ("You are a web research assistant. Search as needed, then answer the query concisely and "
          "factually using only what you found. Prefer primary and official sources, note disagreement "
          "between sources, include dates where relevant, and say plainly if you found nothing.")


def _get(obj: Any, key: str, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def format_response(content: list) -> str:
    """Turn response blocks into 'answer text' + numbered sources."""
    text_parts, sources, queries = [], {}, []  # sources: url -> title (insertion-ordered)

    def add(url, title):
        if url and url not in sources:
            sources[url] = title or url

    for block in content:
        t = _get(block, "type")
        if t == "text":
            text_parts.append(_get(block, "text", ""))
            for c in _get(block, "citations", None) or []:
                add(_get(c, "url"), _get(c, "title"))
        elif t == "server_tool_use":
            q = (_get(block, "input", None) or {}).get("query")
            if q:
                queries.append(q)
        elif t == "web_search_tool_result":
            res = _get(block, "content")
            if isinstance(res, list):
                for r in res:
                    add(_get(r, "url"), _get(r, "title"))
            elif res is not None:  # error object, not a list: the call still returned HTTP 200
                code = _get(res, "error_code", "unknown_error")
                raise ToolError(f"search failed: {code}")
    answer = "".join(text_parts).strip()
    if not answer:
        raise ToolError("search returned no answer")
    out = answer
    if sources:
        out += "\n\nSources:\n" + "\n".join(f"[{i}] {title} - {url}" for i, (url, title) in enumerate(sources.items(), 1))
    return out


def make_web_search(client: Any = None, model: str = SEARCH_MODEL, max_uses: int = 5) -> Tool:
    def get_client():
        nonlocal client
        if client is None:
            import anthropic  # lazy: tests and file-only tools don't need the SDK
            client = anthropic.Anthropic()
        return client

    def run(query: str, allowed_domains: list[str] | None = None, blocked_domains: list[str] | None = None) -> str:
        if not query or not query.strip():
            raise ToolError("query must not be empty")
        if allowed_domains and blocked_domains:
            raise ToolError("use allowed_domains or blocked_domains, not both")
        spec: dict = {"type": WEB_SEARCH_TOOL, "name": "web_search", "max_uses": max_uses}
        if allowed_domains:
            spec["allowed_domains"] = allowed_domains
        if blocked_domains:
            spec["blocked_domains"] = blocked_domains

        messages: list = [{"role": "user", "content": query}]
        content: list = []
        for _ in range(MAX_CONTINUATIONS + 1):
            resp = get_client().messages.create(
                model=model, max_tokens=16000, system=SYSTEM, tools=[spec], messages=messages)
            if resp.stop_reason == "refusal":
                raise ToolError("the search model declined this query")
            content += list(resp.content)
            if resp.stop_reason != "pause_turn":
                break
            # Server-side tool loop hit its iteration limit: resume by echoing the turn back.
            messages = [messages[0], {"role": "assistant", "content": content}]
        else:
            raise ToolError("search did not finish; try a narrower query")
        if resp.stop_reason == "max_tokens":
            raise ToolError("search answer was cut off; try a narrower query")
        return format_response(content)

    return Tool(
        "web_search", DESCRIPTION,
        {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
            "query": {"type": "string", "description": "A specific question or search phrase."},
            "allowed_domains": {"type": "array", "items": {"type": "string"},
                                "description": "Only use results from these domains, e.g. ['docs.python.org']."},
            "blocked_domains": {"type": "array", "items": {"type": "string"},
                                "description": "Never use results from these domains."}}},
        run)
