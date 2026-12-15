"""Chapter 1, Topic 9: run the review agent on a file. Needs a real model.

  python -m demos.run_agent demos/sample_vulnerable.py

Needs OPENROUTER_API_KEY and REVIEW_MODEL in .env (see .env.example).
"""

import os
import sys
from pathlib import Path

from reviewer import llm  # noqa: F401  (loads .env)
from reviewer.agent import AgentError, review_function, split_functions


def main() -> None:
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        sys.exit("Set OPENROUTER_API_KEY and REVIEW_MODEL in .env first (see .env.example).")
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "demos/sample_vulnerable.py")
    for fn in split_functions(target.name, target.read_text(encoding="utf-8")):
        try:
            run = review_function(target.parent, fn)
            found = [f"{v.kind} @ {v.lines}" for v in run.report.vulnerabilities] or ["clean"]
            print(f"{fn.name:<16} {', '.join(found)}   ({run.tool_calls} tool calls)")
        except AgentError as exc:
            print(f"{fn.name:<16} FAILED: {exc}")


if __name__ == "__main__":
    main()
