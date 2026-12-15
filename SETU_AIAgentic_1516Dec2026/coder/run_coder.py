"""Multi-agent coder: turn a short brief into a small working app.

  python -m coder.run_coder "A todo app with users and tasks" \
      --model deepseek/deepseek-v4-pro --out work/coder/deepseek

Roles (all use the same --model): planner -> coder (one call per file) ->
reviewer -> fixer (only files the reviewer flagged). Stdlib only (urllib), so it
runs without the course's heavy dependencies. It deliberately does NOT go through
reviewer/llm.py: that module redacts names from every request, which would
corrupt generated code. Needs OPENROUTER_API_KEY.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://openrouter.ai/api/v1/chat/completions"
STATS = {"calls": 0, "in": 0, "out": 0, "seconds": 0.0}

PLANNER = ("You are a software architect. Given a brief, design a SMALL app that uses ONLY the Python 3 "
           "standard library (http.server, sqlite3, json, hashlib, unittest). No pip installs. Reply with JSON "
           'only: {"summary": str, "run": "command to start it", "files": [{"path": str, "purpose": str}]}. '
           "Include a README.md and a tests/test_app.py (unittest) that exercises the core logic without "
           "starting a server. At most 8 files. Put the data layer, HTTP layer and entry point in separate files.")
CODER = ("You are a careful Python developer. Write exactly ONE file of the app, complete and runnable. "
         "Use only the standard library. Match the names, function signatures and routes already used in the "
         "plan and in the files written so far. Reply with the file's contents only, in one fenced code block.")
REVIEWER = ("You are a strict code reviewer. Read the whole app and find real bugs: wrong imports, mismatched "
            "function names or signatures between files, broken routes, SQL errors, missing password hashing, "
            'tests that cannot pass. Reply with JSON only: {"issues": [{"path": str, "problem": str}]}. '
            'Return {"issues": []} if the app is sound. Do not report style nits.')
FIXER = ("You fix one file of a Python app given the reviewer's problems. Reply with the complete corrected "
         "file in one fenced code block, nothing else.")


def chat(model: str, system: str, user: str, max_tokens: int = 6000) -> str:
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    headers = {"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY'].strip()}",
               "Content-Type": "application/json"}
    for attempt in range(6):
        t0 = time.time()
        try:
            req = urllib.request.Request(URL, json.dumps(body).encode(), headers, method="POST")
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.load(r)
            if "error" in data:
                raise RuntimeError(data["error"])
            STATS["calls"] += 1
            STATS["seconds"] += time.time() - t0
            usage = data.get("usage") or {}
            STATS["in"] += usage.get("prompt_tokens", 0)
            STATS["out"] += usage.get("completion_tokens", 0)
            return data["choices"][0]["message"].get("content") or ""
        except (urllib.error.URLError, TimeoutError, RuntimeError, KeyError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (402, 408, 429, 500, 502, 503, 504):
                raise
            if attempt == 5:
                raise
            time.sleep(5 * 2 ** attempt if isinstance(exc, urllib.error.HTTPError) and exc.code == 402 else 2 ** attempt)
    raise AssertionError("unreachable")


def json_from(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    text = m.group(1) if m else text
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def code_from(text: str) -> str:
    blocks = re.findall(r"```[\w.+-]*\n(.*?)```", text, re.S)
    return (max(blocks, key=len) if blocks else text).strip("\n") + "\n"


def safe_path(root: Path, rel: str) -> Path:
    p = (root / rel).resolve()
    if root.resolve() not in p.parents:
        raise ValueError(f"plan path escapes output dir: {rel}")
    return p


def run(brief: str, model: str, out: Path, log=print) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    log(f"[planner] {model}")
    plan = json_from(chat(model, PLANNER, f"Brief: {brief}"))
    files = plan["files"][:8]
    written: dict[str, str] = {}
    for f in files:
        log(f"[coder] {f['path']}")
        context = "\n\n".join(f"--- {p} ---\n{c}" for p, c in written.items()) or "(none yet)"
        user = (f"Brief: {brief}\nPlan: {json.dumps(plan)}\nFiles written so far:\n{context}\n\n"
                f"Write this file now: {f['path']} ({f['purpose']})")
        written[f["path"]] = code_from(chat(model, CODER, user))
        p = safe_path(out, f["path"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(written[f["path"]], encoding="utf-8")
    log("[reviewer]")
    dump = "\n\n".join(f"--- {p} ---\n{c}" for p, c in written.items())
    try:
        issues = json_from(chat(model, REVIEWER, f"Brief: {brief}\n\n{dump}")).get("issues", [])
    except (ValueError, json.JSONDecodeError):
        issues = []
    by_file: dict[str, list[str]] = {}
    for i in issues:
        if i.get("path") in written:
            by_file.setdefault(i["path"], []).append(i.get("problem", ""))
    for path, problems in by_file.items():
        log(f"[fixer] {path}: {len(problems)} issue(s)")
        user = f"Other files:\n{dump}\n\nFix {path}. Problems:\n- " + "\n- ".join(problems)
        written[path] = code_from(chat(model, FIXER, user))
        safe_path(out, path).write_text(written[path], encoding="utf-8")
    result = {"model": model, "brief": brief, "plan": plan, "files": sorted(written),
              "issues_found": len(issues), "stats": STATS | {"seconds": round(STATS["seconds"], 1)}}
    (out / "run.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("brief")
    ap.add_argument("--model", required=True, help="OpenRouter model id")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        raise SystemExit("Set OPENROUTER_API_KEY first.")
    print(json.dumps(run(args.brief, args.model, args.out), indent=2))


if __name__ == "__main__":
    main()
