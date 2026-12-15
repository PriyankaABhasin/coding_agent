"""Helper: append every prompt typed to Claude Code to work/prompts.log.

Run by a UserPromptSubmit hook (.claude/settings.json), which passes a JSON
object on stdin. work/ is git-ignored, so the log never leaves this machine.
Always exits 0 so a logging problem can never block a prompt.
"""

import json
import sys
import time
from pathlib import Path

LOG = Path(__file__).resolve().parents[1] / "work" / "prompts.log"


def main() -> None:
    try:
        prompt = json.load(sys.stdin).get("prompt", "")
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{prompt}\n")
    except Exception as exc:  # never block the user's prompt
        print(f"log_prompt: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
