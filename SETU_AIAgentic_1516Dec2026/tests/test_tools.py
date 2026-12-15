"""Chapter 1, Topics 5, 7 and 8: the commit-bound tools are safe and honest."""

import pytest

from reviewer import tools as tools_module
from reviewer.tools import cap, check_commit, make_reader, make_tools, safe_path


@pytest.fixture
def repo(target_build):
    return target_build["target"]


def tool_fns(sha, repo, **kwargs):
    return {tool.name: tool.fn for tool in make_tools(sha, repo, **kwargs)}


@pytest.mark.parametrize("bad", ["../../.env", "../outside.txt", "reports/../../x", "/etc/passwd", ""])
def test_safe_path_blocks_escapes_and_absolute_paths(repo, bad):
    with pytest.raises(PermissionError):
        safe_path(bad, repo)


def test_safe_path_allows_normal_paths(repo):
    assert safe_path("app.py", repo) == "app.py"
    assert safe_path("./reports/../app.py", repo) == "app.py"


@pytest.mark.parametrize("bad", ["--output=x", "-p", "HEAD", "main", "abc", "DA120AC", "da120ac; rm -rf /"])
def test_commit_validation_blocks_options_and_non_shas(bad):
    with pytest.raises(ValueError):
        check_commit(bad)


def test_make_tools_rejects_option_injection_before_git_runs(repo):
    with pytest.raises(ValueError):
        make_tools("--output=x", repo)
    assert not (repo / "x").exists()


def test_cap_appends_a_truncation_note():
    out = cap("a" * 7000)
    assert out.startswith("a" * 6000)
    assert "[truncated: 1000 of 7000 characters cut" in out and "narrower range" in out
    assert cap("short") == "short"
    assert cap("a" * 7000, enabled=False) == "a" * 7000


def test_caps_can_be_disabled_by_flag_or_argument(repo, target_build, monkeypatch):
    sha = target_build["by_id"]["vendored"]["sha"]
    assert "[truncated" in tool_fns(sha, repo)["get_diff"]()
    assert "[truncated" not in tool_fns(sha, repo, caps=False)["get_diff"]()
    monkeypatch.setattr(tools_module, "CAPS_ENABLED", False)
    assert "[truncated" not in tool_fns(sha, repo)["get_diff"]()


def test_get_diff_starts_with_sha_and_subject(repo, target_build):
    entry = target_build["by_id"]["sqli"]
    diff = tool_fns(entry["sha"][:7], repo)["get_diff"]()
    assert diff.splitlines()[:2] == [entry["sha"], entry["message"]]
    assert "+    sql = f\"SELECT" in diff


def test_read_file_numbers_lines_and_reads_the_commit_not_the_worktree(repo, target_build):
    base = target_build["base"]
    out = tool_fns(base, repo)["read_file"]("app.py", 1, 3)
    header, first = out.splitlines()[:2]
    assert header.startswith("app.py lines 1-3 of ")
    assert first.startswith("   1  # =====")
    # The working tree is at the last seed, which has /export; the base does not.
    assert "/export" in (repo / "app.py").read_text()
    assert "/export" not in tool_fns(base, repo)["read_file"]("app.py", 1, 200)


def test_read_file_limits_lines_per_call(repo, target_build):
    sha = target_build["by_id"]["vendored"]["sha"]
    out = tool_fns(sha, repo, caps=False)["read_file"]("vendor/icd10_codes.py", 1, 5000)
    assert out.splitlines()[0] == "vendor/icd10_codes.py lines 1-200 of 6009"
    assert "call read_file with start_line=201" in out


def test_read_file_missing_file_and_escape(repo, target_build):
    fns = tool_fns(target_build["base"], repo)
    with pytest.raises(FileNotFoundError):
        fns["read_file"]("settings_loader.py")
    with pytest.raises(PermissionError):
        fns["read_file"]("../../.env")


def test_search_code(repo, target_build):
    entry = target_build["by_id"]["pickle"]
    fns = tool_fns(entry["sha"], repo)
    line = next(e["line"] for e in entry["expected"])
    assert f"app.py:{line}:" in fns["search_code"]("pickle.loads")
    assert fns["search_code"]("--no-such-thing").startswith("No matches")


def test_reader_returns_none_for_missing_or_unsafe(repo, target_build):
    read = make_reader(target_build["base"], repo)
    assert "Flask" in read("app.py")
    assert read("nope.py") is None and read("../../.env") is None


# Chapter 2: the policy tool
def test_get_policy_hit_miss_and_bare_miss():
    from reviewer.tools import get_policy, make_policy_tool

    assert get_policy("log-1").startswith("## LOG-1: No personal or health data in logs")
    miss = get_policy("logging")
    assert miss.startswith("No policy section 'logging'. Valid section IDs: LOG-1, LOG-2")
    assert get_policy("logging", bare_miss=True) == "not found"
    assert make_policy_tool(bare_miss=True).fn(section="LOG") == "not found"
    assert "LOG-2" in make_policy_tool().fn(section="LOG-2")
