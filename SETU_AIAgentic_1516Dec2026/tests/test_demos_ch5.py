"""Chapter 5 (demos): d01 and d03 run offline; d02 needs a key and says so."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_demo(name, tmp_path):
    env = {**os.environ, "ANTHROPIC_API_KEY": "", "TARGET_REPO": str(tmp_path / "none")}
    return subprocess.run([sys.executable, "-m", f"demos.ch5.{name}"], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=180)


def test_d01_shows_what_the_hunk_hides(tmp_path):
    result = run_demo("d01_ast_context", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "CONTEXT PACK" in result.stdout and "Decorator @login_required: not in the hunk" in result.stdout
    assert "Where does `term` come from?" in result.stdout


def test_d03_sarif_is_valid(tmp_path):
    result = run_demo("d03_sarif", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "\n  valid\n" in result.stdout and "external/cwe/cwe-89" in result.stdout


def test_d02_needs_a_key(tmp_path):
    result = run_demo("d02_scanner_vs_llm", tmp_path)
    assert result.returncode != 0 and "ANTHROPIC_API_KEY" in result.stderr
