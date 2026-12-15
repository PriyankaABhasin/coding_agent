"""Chapter 8 (demos): d02 runs offline; d01 and d03 need the pgvector container."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_kb import needs_pgvector

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_demo(name):
    env = {**os.environ, "ANTHROPIC_API_KEY": ""}
    return subprocess.run([sys.executable, "-m", f"demos.ch8.{name}"], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=300)


def test_d02_citation_check():
    result = run_demo("d02_citation_check")
    assert result.returncode == 0, result.stderr
    assert "REJECTED  findings[0].controls[0]: GDPR Art. 9 was not returned" in result.stdout
    assert "HIPAA 164.308(a)(1) is not in the knowledge base" in result.stdout
    assert "stop_reason = submitted" in result.stdout


@pytest.mark.pgvector
@needs_pgvector
def test_d01_chunking():
    result = run_demo("d01_chunking")
    assert result.returncode == 0, result.stderr
    assert "per-control: 5/5" in result.stdout


@pytest.mark.pgvector
@needs_pgvector
def test_d03_erasure():
    result = run_demo("d03_erasure")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "TICKET-4711 erased: yes;  TICKET-0815 untouched: yes" in result.stdout
