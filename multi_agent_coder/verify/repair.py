"""Verify a generated project and let the backend agent repair it, for a bounded number of rounds."""
from __future__ import annotations

from typing import Callable

from verify.runner import VerifyResult


def verify_and_repair(agent, spec, project, rounds: int = 2, verify: Callable | None = None,
                      log: Callable[[str], None] = print) -> tuple[VerifyResult, list[str]]:
    """Returns (final result, one report per round). Repairs at most `rounds` times, re-verifying after each."""
    if verify is None:
        from verify.runner import Verifier
        verify = Verifier()
    reports: list[str] = []
    result = verify(project, spec, getattr(agent, "run_info", None))
    for n in range(rounds + 1):
        reports.append(f"## Round {n}: {'PASS' if result.ok else 'FAIL'}\n\n```\n{result.report()}\n```\n")
        log(f"verify round {n}: {'PASS' if result.ok else 'FAIL'}")
        if result.ok or n == rounds:
            break
        changed = agent.repair(spec, project, result.report())
        log(f"repair {n + 1}: rewrote {len(changed)} files")
        result = verify(project, spec, getattr(agent, "run_info", None))
    return result, reports
