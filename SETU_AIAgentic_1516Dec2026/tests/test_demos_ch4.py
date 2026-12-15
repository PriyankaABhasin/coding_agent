"""Chapter 4 (demos): the three MCP demos run offline and show what they claim."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_demo(name, tmp_path):
    env = {**os.environ, "ANTHROPIC_API_KEY": "", "TARGET_REPO": str(tmp_path / "none")}
    result = subprocess.run([sys.executable, "-m", f"demos.ch4.{name}"], cwd=REPO_ROOT, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "=" * 72 in result.stdout
    return result.stdout


def test_d01_shows_the_lifecycle(tmp_path):
    out = run_demo("d01_hello_mcp", tmp_path)
    for frame in ['"method":"initialize"', '"method":"notifications/initialized"',
                  '"method":"tools/list"', '"method":"tools/call"']:
        assert frame in out
    assert '"isError": false' in out and "known_routes" in out


def test_d02_blocks_the_write_tool(tmp_path):
    out = run_demo("d02_allow_list", tmp_path)
    assert "repo__comment_on_commit in registry? False" in out
    assert "ERROR: tool 'repo__comment_on_commit' is not allowed" in out
    assert "comments stored on the server: False" in out
    assert "Refusing tool 'repo__comment_on_commit'" in out


def test_d03_refuses_the_poisoned_description(tmp_path):
    out = run_demo("d03_tool_poisoning", tmp_path)
    assert "REFUSED: Refusing to start MCP server 'docs'" in out
    assert "+<IMPORTANT>" in out and "handed out the poisoned tool" not in out
    assert not (REPO_ROOT / "servers" / "pins.json").exists() or "docs" not in \
        (REPO_ROOT / "servers" / "pins.json").read_text()
