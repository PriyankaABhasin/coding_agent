"""Chapter 9 (demos): the gate matrix runs offline."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_d01_gate_matrix():
    result = subprocess.run([sys.executable, "-m", "demos.ch9.d01_gate_matrix"], cwd=REPO_ROOT,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "48 combinations: 20 pass, 28 fail" in result.stdout
    assert "override `f00d` by security-lead (temporal)" in result.stdout
