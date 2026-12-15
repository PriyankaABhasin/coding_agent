"""CLI: brief -> architect -> backend.   python run.py "brief text" -o out/"""
from __future__ import annotations

import argparse
from pathlib import Path

from agents.architect import ArchitectAgent
from agents.backend import BackendAgent
from llm import make_llm


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("brief", help="product brief text, or path to a text file")
    ap.add_argument("-o", "--out", default="out")
    ap.add_argument("--stack")
    ap.add_argument("--model", help="e.g. deepseek/deepseek-v4-pro or z-ai/glm-5.3 (OpenRouter), or a Claude model id")
    ap.add_argument("--max-tokens", type=int, help="max output tokens per call (OpenRouter reserves credit for this up front)")
    ap.add_argument("--design-only", action="store_true", help="stop after the architecture spec")
    a = ap.parse_args()

    brief = Path(a.brief).read_text() if Path(a.brief).is_file() else a.brief
    llm = make_llm(a.model, a.max_tokens)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    spec = ArchitectAgent(llm).design(brief, a.stack)
    (out / "architecture.json").write_text(spec.to_json())
    (out / "architecture.md").write_text(spec.to_markdown())
    print(f"architect: wrote spec ({len(spec.endpoints)} endpoints, {len(spec.entities)} entities)")
    if a.design_only:
        return
    files = BackendAgent(llm).build(spec, out / "backend")
    print(f"backend: wrote {len(files)} files to {out / 'backend'}")


if __name__ == "__main__":
    main()
