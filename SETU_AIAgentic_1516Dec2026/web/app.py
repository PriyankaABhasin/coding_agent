"""Chapter 1, Topic 9: a one-page web app. Upload a Python file, see its vulnerabilities.

  python -m uvicorn web.app:app --port 8000      then open http://127.0.0.1:8000

Needs OPENROUTER_API_KEY and REVIEW_MODEL (see .env.example). The page is a thin
layer: all the work is reviewer.agent.review_function, one call per function.
"""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from reviewer import llm  # noqa: F401  (loads .env)
from reviewer.agent import AgentError, review_function, split_functions

MAX_BYTES = 200_000  # a review calls the model once per function: keep uploads small
app = FastAPI(title="Vulnerability finder")
INDEX = Path(__file__).with_name("index.html")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(INDEX)


@app.post("/api/review")
async def review(file: UploadFile = File(...)) -> dict:
    name = Path(file.filename or "upload.py").name
    if not name.endswith(".py"):
        raise HTTPException(400, "Upload a .py file")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, f"File is larger than {MAX_BYTES // 1000} KB")
    try:
        source = raw.decode("utf-8")
        functions = split_functions(name, source)
    except (UnicodeDecodeError, SyntaxError) as exc:
        raise HTTPException(400, f"Could not parse {name} as Python: {exc}") from None
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        raise HTTPException(503, "Server is missing OPENROUTER_API_KEY")

    lines = source.splitlines()
    # The agent's read tools look inside this folder, so it holds only the upload.
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / name).write_text(source, encoding="utf-8")

        def one(fn) -> dict:
            out = {"function": fn.name, "start_line": fn.start_line, "end_line": fn.end_line,
                   "vulnerabilities": [], "error": None}
            try:
                for v in review_function(Path(tmp), fn).report.vulnerabilities:
                    out["vulnerabilities"].append({"kind": v.kind, "lines": [
                        {"line": n, "code": lines[n - 1]} for n in v.lines]})
            except Exception as exc:  # one function failing must not hide the others
                out["error"] = str(exc) if isinstance(exc, AgentError) else f"{type(exc).__name__}: {exc}"
            return out

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(one, functions))
    return {"file": name, "functions": results,
            "total": sum(len(r["vulnerabilities"]) for r in results)}
