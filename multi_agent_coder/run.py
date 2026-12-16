"""CLI: brief -> architect -> backend -> run-and-test (verify + repair).   python run.py "brief text" -o out/"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agents.architect import ArchitectAgent, ArchitectureSpec
from agents.backend import BackendAgent
from llm import make_llm


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("brief", help="product brief text, or path to a text file")
    ap.add_argument("-o", "--out", default="out")
    ap.add_argument("--stack")
    ap.add_argument("--model", help="e.g. deepseek/deepseek-v4-pro or z-ai/glm-5.3 (OpenRouter), or a Claude model id")
    ap.add_argument("--max-tokens", type=int, help="max output tokens per call (OpenRouter reserves credit for this up front)")
    ap.add_argument("--spec", help="reuse an existing architecture.json instead of running the architect")
    ap.add_argument("--no-verify", action="store_true",
                    help="skip running the generated backend (verification executes model-written code, unsandboxed)")
    ap.add_argument("--verify-rounds", type=int, default=2, help="max repair rounds after a failed verification")
    ap.add_argument("--design-only", action="store_true", help="stop after the architecture spec")
    a = ap.parse_args()

    brief = Path(a.brief).read_text() if Path(a.brief).is_file() else a.brief
    llm = make_llm(a.model, a.max_tokens)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.spec:
        spec = ArchitectureSpec.from_dict(json.loads(Path(a.spec).read_text()))
        print(f"architect: reusing {a.spec}")
    else:
        spec = ArchitectAgent(llm).design(brief, a.stack)
        print(f"architect: wrote spec ({len(spec.endpoints)} endpoints, {len(spec.entities)} entities)")
    (out / "architecture.json").write_text(spec.to_json())
    (out / "architecture.md").write_text(spec.to_markdown())
    if a.design_only:
        return
    backend = BackendAgent(llm)
    files = backend.build(spec, out / "backend")
    print(f"backend: wrote {len(files)} files to {out / 'backend'}")
    if a.no_verify:
        return
    from verify.repair import verify_and_repair
    print("verify: installing, booting and testing the generated backend (runs model-written code)")
    result, reports = verify_and_repair(backend, spec, out / "backend", rounds=a.verify_rounds)
    (out / "verification.md").write_text("# Verification\n\n" + "\n".join(reports))
    print(f"verify: {'PASS' if result.ok else 'FAIL'} (details in {out / 'verification.md'})")
    if not result.ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
