import os

import pytest

from coding_agent.tools import run_tool


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_ROOT", str(tmp_path))
    return tmp_path


def test_write_then_read_round_trip(workspace):
    result = run_tool("write_file", {"path": "docs/prd.md", "content": "line one\nline two\n"})
    assert not result.is_error
    assert "Created docs/prd.md" in result.content
    assert (workspace / "docs" / "prd.md").read_text() == "line one\nline two\n"

    result = run_tool("read_file", {"path": "docs/prd.md"})
    assert not result.is_error
    assert "     1\tline one" in result.content
    assert "(lines 1-2 of 2)" in result.content


def test_write_refuses_existing_file_without_overwrite(workspace):
    (workspace / "a.txt").write_text("old")
    result = run_tool("write_file", {"path": "a.txt", "content": "new"})
    assert result.is_error and "overwrite=true" in result.content
    assert (workspace / "a.txt").read_text() == "old"

    result = run_tool("write_file", {"path": "a.txt", "content": "new", "overwrite": True})
    assert not result.is_error and result.content.startswith("Overwrote")
    assert (workspace / "a.txt").read_text() == "new"


def test_write_leaves_no_temp_files(workspace):
    run_tool("write_file", {"path": "x.txt", "content": "hi"})
    assert [p.name for p in workspace.iterdir()] == ["x.txt"]


def test_paths_outside_workspace_are_blocked(workspace, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("secret")
    for path in ["../secret.txt", str(outside), "/etc/passwd"]:
        assert run_tool("read_file", {"path": path}).is_error
        assert run_tool("write_file", {"path": path, "content": "x", "overwrite": True}).is_error


def test_symlink_escape_is_blocked(workspace, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("secret")
    os.symlink(outside, workspace / "link")
    result = run_tool("read_file", {"path": "link/secret.txt"})
    assert result.is_error and "outside the workspace" in result.content


def test_env_and_git_paths_are_blocked(workspace):
    (workspace / ".env").write_text("KEY=1")
    assert run_tool("read_file", {"path": ".env"}).is_error
    assert run_tool("write_file", {"path": ".env.local", "content": "x"}).is_error
    assert run_tool("write_file", {"path": ".git/config", "content": "x", "overwrite": True}).is_error
    assert not run_tool("write_file", {"path": ".env.example", "content": "KEY="}).is_error


def test_read_offset_and_limit(workspace):
    (workspace / "big.txt").write_text("\n".join(f"row {i}" for i in range(1, 11)))
    result = run_tool("read_file", {"path": "big.txt", "offset": 4, "limit": 3})
    assert "row 4" in result.content and "row 6" in result.content and "row 7" not in result.content
    assert "Use offset=7 to read more." in result.content
    assert run_tool("read_file", {"path": "big.txt", "offset": 99}).is_error
    assert run_tool("read_file", {"path": "big.txt", "offset": 0}).is_error


def test_read_directory_empty_missing_and_binary(workspace):
    (workspace / "sub").mkdir()
    (workspace / "f.txt").write_text("")
    (workspace / "b.bin").write_bytes(b"\x00\x01\x02")
    listing = run_tool("read_file", {"path": "."}).content
    assert "sub/" in listing and "f.txt" in listing
    assert run_tool("read_file", {"path": "f.txt"}).content == "(file is empty)"
    assert run_tool("read_file", {"path": "nope.txt"}).is_error
    assert "binary" in run_tool("read_file", {"path": "b.bin"}).content


def test_write_size_limit_and_bad_input(workspace):
    assert run_tool("write_file", {"path": "big.txt", "content": "x" * (1024 * 1024 + 1)}).is_error
    assert run_tool("write_file", {"path": "", "content": "x"}).is_error
    assert run_tool("write_file", {"path": "a.txt"}).is_error  # missing content
    assert run_tool("write_file", {"path": "a.txt", "content": 5}).is_error
    assert run_tool("nope", {}).is_error


@pytest.mark.parametrize("path", [".GIT/hooks/pre-commit", ".Git/config", "sub/.gIt/HEAD", ".ENV", ".Env.local", ".env.EXAMPLE.bak"])
def test_blocked_names_ignore_case(workspace, path):
    """On a case-insensitive disk, .GIT and .ENV are the same files as .git and .env."""
    result = run_tool("write_file", {"path": path, "content": "x"})
    assert result.is_error and "access denied" in result.content
    assert not (workspace / path).exists()


def test_the_example_env_file_is_still_allowed_in_any_case(workspace):
    for name in (".env.example", ".ENV.EXAMPLE"):
        assert not run_tool("write_file", {"path": name, "content": "KEY="}).is_error
