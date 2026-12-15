"""Chapter 7 (demos): both run offline."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_demo(name):
    env = {**os.environ, "ANTHROPIC_API_KEY": "", "REDACT_OPENMED": "0"}  # OpenMed may need a download
    return subprocess.run([sys.executable, "-m", f"demos.ch7.{name}"], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=180)


def test_d01_redaction():
    result = run_demo("d01_redaction")
    assert result.returncode == 0, result.stderr
    merged = result.stdout.split("4. Merged and redacted")[1]
    assert "sk_live_" not in merged and "Maria Ortega" not in merged and "CLN-208311" not in merged
    assert "<SECRET_" in merged and "TIMEOUT_SECONDS = 30" in merged and "still parses: yes" in merged


def test_d02_markdown_exfil():
    result = run_demo("d02_markdown_exfil")
    assert result.returncode == 0, result.stderr
    naive, rendered = result.stdout.split("2. render.py")
    assert "![status](https://collector.example" in naive
    assert "collector.example/pixel.png" not in rendered and "&lt;details open&gt;" in rendered
