"""Chapter 2 (test helpers): scripted model turns, findings and API errors used across tests."""

from reviewer.tools import make_reader


def tool_turn(name, args=None, text="Plan: next step."):
    return {"text": text, "tool_uses": [{"name": name, "input": args or {}}]}


def verdict(v="confirmed", confidence=0.9, reason="The code shows it."):
    return tool_turn("submit_verdict", {"verdict": v, "reason": reason, "confidence": confidence})


def finding_at(target_build, seed_id, index=0, **overrides):
    """A valid finding pointing at an expected item of a seed, evidence read at the commit."""
    entry = target_build["by_id"][seed_id]
    item = entry["expected"][index]
    text = make_reader(entry["sha"], target_build["target"])(item["file"])
    finding = {"file": item["file"], "line": item["line"], "severity": item["severity"],
               "category": item["category"], "title": item["note"][:100],
               "evidence": text.splitlines()[item["line"] - 1].strip(),
               "recommendation": "Fix it.", "confidence": 0.9, "cwe": item["cwe"]}
    return {**finding, **overrides}


def unwrap(text):
    """Chapter 7: the content inside an injection.delimit() block (or the text, if not delimited)."""
    import re

    found = re.fullmatch(r'<untrusted [^\n]*>\n(.*)\n</untrusted [^\n]*>', text, re.S)
    return found[1] if found else text


def report(commit, *findings):
    return {"commit": commit, "summary": "Review summary.", "findings": list(findings)}


def api_error(cls_name, message, status=400):
    """An anthropic API error (e.g. "AuthenticationError"), built the way the installed SDK expects."""
    import importlib
    import importlib.util

    import anthropic

    http = importlib.import_module("httpx2" if importlib.util.find_spec("httpx2") else "httpx")
    response = http.Response(status, request=http.Request("POST", "https://api.invalid/v1/messages"))
    return getattr(anthropic, cls_name)(message, response=response, body=None)


def bad_request(message):
    return api_error("BadRequestError", message, 400)
