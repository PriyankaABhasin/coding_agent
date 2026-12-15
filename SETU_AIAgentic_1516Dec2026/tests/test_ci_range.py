"""Chapter 9, Topic 81: range reviews use the merge base; CI platforms are detected from their variables."""

import json
import os
import subprocess

import pytest

from reviewer import tools
from reviewer.ci import run


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(repo),
                               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x.test",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x.test",
                               "PATH": os.environ["PATH"]}).stdout.strip()


def commit(repo, files, message):
    for name, text in files.items():
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """main: A -> D (main moves on); feature: A -> B -> C (the pull request)."""
    git(tmp_path, "init", "-q", "-b", "main")
    a = commit(tmp_path, {"app.py": "def home():\n    return 'hi'\n", "db.py": "X = 1\n"}, "A: base")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    b = commit(tmp_path, {"app.py": "def home():\n    return 'hi'\n\ndef new():\n    return 1\n"}, "B: add new")
    c = commit(tmp_path, {"util.py": "import pickle\n"}, "C: add util")
    git(tmp_path, "checkout", "-q", "main")
    d = commit(tmp_path, {"db.py": "X = 2\n"}, "D: main moves on")
    git(tmp_path, "tag", "v1.0", a)
    git(tmp_path, "tag", "v1.1", c)
    return {"path": tmp_path, "a": a, "b": b, "c": c, "d": d}


def test_range_review_diffs_from_the_merge_base_and_reads_at_head(repo):
    spec = tools.range_spec(repo["d"], repo["c"])  # PR: base branch tip (D) ... PR head (C)
    assert tools.merge_base(spec, repo["path"]) == repo["a"]
    get_diff, read_file, _ = tools.make_tools(spec, repo["path"])
    diff = get_diff.fn()
    assert diff.splitlines()[0] == repo["c"] and "2 commit(s)" in diff
    assert "+def new():" in diff and "+import pickle" in diff
    assert "X = 2" not in diff and "db.py" not in diff  # main's own change is not the PR's
    assert "def new" in read_file.fn("app.py") and tools.make_reader(spec, repo["path"])("util.py")
    assert tools.changed_files(spec, repo["path"]) == ["app.py", "util.py"]


def test_single_commits_still_work_and_bad_ranges_are_refused(repo):
    assert tools.split_range(repo["c"]) == (None, repo["c"])
    assert "+import pickle" in tools.diff_text(repo["c"], repo["path"])
    for bad in ("main...feature", f"{repo['a']}..{repo['c']}", f"--output=x...{repo['c']}"):
        with pytest.raises(ValueError):
            tools.check_commit(bad)


def test_signals_and_context_follow_the_range(repo):
    from reviewer.context import changed_lines

    spec = tools.range_spec(repo["d"], repo["c"])
    assert set(changed_lines(spec, repo["path"])) == {"app.py", "util.py"}


def test_github_pull_request_and_tag_detection(repo, tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 7, "base": {"sha": repo["d"]},
                                                  "head": {"sha": repo["c"]}}}))
    env = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(event),
           "GITHUB_REPOSITORY": "o/r", "GITHUB_BASE_REF": "main", "GITHUB_SHA": "f" * 40}
    ctx = run.detect(env, repo["path"])
    assert (ctx["kind"], ctx["pr"], ctx["base"], ctx["head"]) == ("pr", 7, repo["d"], repo["c"])
    tag = run.detect({"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/tags/v1.1",
                      "GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "v1.1", "GITHUB_SHA": repo["c"]}, repo["path"])
    assert (tag["kind"], tag["base"], tag["head"]) == ("tag", repo["a"], repo["c"])  # previous tag v1.0


def test_bitbucket_pull_request_and_tag_detection(repo):
    git(repo["path"], "update-ref", "refs/remotes/origin/main", repo["d"])
    env = {"BITBUCKET_COMMIT": repo["c"], "BITBUCKET_PR_ID": "12", "BITBUCKET_PR_DESTINATION_BRANCH": "main",
           "BITBUCKET_REPO_FULL_NAME": "clinic/app"}
    ctx = run.detect(env, repo["path"])
    assert (ctx["platform"], ctx["kind"], ctx["pr"], ctx["base"]) == ("bitbucket", "pr", "12", repo["d"])
    tag = run.detect({"BITBUCKET_COMMIT": repo["c"], "BITBUCKET_TAG": "v1.1"}, repo["path"])
    assert (tag["kind"], tag["base"]) == ("tag", repo["a"])
    with pytest.raises(ValueError):
        run.branch_sha(repo["path"], "--upload-pack=evil")


def test_first_tag_reviews_from_the_root_commit(repo):
    assert run.previous_tag(repo["path"], repo["a"]) == repo["a"]  # no earlier tag: the root


def test_review_and_gate_writes_reports_and_exits_with_the_gate(repo, tmp_path, capsys):
    spec = tools.range_spec(repo["d"], repo["c"])
    found = {"id": "abc", "file": "util.py", "line": 1, "severity": "critical", "status": "confirmed",
             "cwe": "CWE-502", "title": "Pickle", "evidence": "import pickle", "recommendation": "Use JSON."}
    report = {"status": "complete", "commit": spec, "max_severity": "critical", "findings": [found]}
    from reviewer.ci import gate

    code = run.review_and_gate(spec, {"platform": "local"}, repo["path"], tmp_path / "out",
                               gate.load_config(), review=lambda: report)
    assert code == 1
    assert json.loads((tmp_path / "out" / "report.json").read_text())["findings"][0]["id"] == "abc"
    sarif = json.loads((tmp_path / "out" / "report.sarif").read_text())
    assert sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "util.py"
    assert json.loads((tmp_path / "out" / "gate.json").read_text())["decision"] == "fail"
    assert "**Gate: FAIL**" in capsys.readouterr().out
    clean = {**report, "max_severity": "none", "findings": []}
    assert run.review_and_gate(spec, {"platform": "local"}, repo["path"], tmp_path / "out",
                               gate.load_config(), review=lambda: clean) == 0


def test_a_review_error_is_incomplete_and_fails(repo, tmp_path):
    from reviewer.ci import gate

    def broken():
        raise ValueError("Commit deadbeef not found")

    assert run.review_and_gate("deadbeef", {"platform": "local"}, repo["path"], tmp_path,
                               gate.load_config(), review=broken) == 1
    assert json.loads((tmp_path / "report.json").read_text())["status"] == "incomplete"
