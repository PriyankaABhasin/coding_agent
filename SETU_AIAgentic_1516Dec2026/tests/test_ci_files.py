"""Chapter 9, Topics 81-85 and 90: the CI files for the target repo, and publishing it."""

import re
import subprocess

import yaml

from reviewer.tools import REPO_ROOT

CI = REPO_ROOT / "ci"


def test_github_workflow_never_uses_pull_request_target():
    text = (CI / "github" / "review.yml").read_text()
    assert "pull_request_target" not in text
    workflow = yaml.safe_load(text)
    triggers = workflow[True]  # YAML 1.1 reads the key "on" as True
    assert set(triggers) == {"pull_request", "push"}
    assert triggers["pull_request"]["paths-ignore"] and triggers["push"]["tags"] == ["v*"]


def test_github_workflow_is_locked_down_and_complete():
    workflow = yaml.safe_load((CI / "github" / "review.yml").read_text())
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write", "checks": "write",
                                       "security-events": "write"}
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert "pull_request.number" in workflow["concurrency"]["group"]
    steps = workflow["jobs"]["review"]["steps"]
    uses = [s["uses"] for s in steps if "uses" in s]
    assert all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)  # actions pinned by commit
    assert steps[0]["with"]["fetch-depth"] == 0
    assert any(s["with"].get("ref") == "${{ env.COURSE_REF }}" for s in steps if "with" in s)
    assert workflow["env"]["COURSE_REF"].startswith("ch")
    run = next(s for s in steps if "reviewer.ci.run" in s.get("run", ""))
    assert run["env"]["ANTHROPIC_API_KEY"] == "${{ secrets.ANTHROPIC_API_KEY }}"
    sarif = next(s for s in steps if "upload-sarif" in s.get("uses", ""))
    assert sarif["if"] == "always()" and sarif["with"]["sarif_file"] == "work/report.sarif"
    artifact = next(s for s in steps if "upload-artifact" in s.get("uses", ""))
    assert artifact["with"]["path"] == "work/report.json"


def test_bitbucket_pipeline():
    pipeline = yaml.safe_load((CI / "bitbucket" / "bitbucket-pipelines.yml").read_text())
    assert set(pipeline["pipelines"]) == {"pull-requests", "tags"}
    assert "**" in pipeline["pipelines"]["pull-requests"] and "v*" in pipeline["pipelines"]["tags"]
    step = pipeline["pipelines"]["tags"]["v*"][0]["step"]
    assert any("python -m reviewer.ci.run" in line for line in step["script"])
    assert "work/report.json" in step["artifacts"] and step["clone"]["depth"] == "full"
    assert ":" in pipeline["image"]["name"] and not pipeline["image"]["name"].endswith(":latest")


def test_pre_commit_hooks_are_pinned_and_local_only():
    config = yaml.safe_load((CI / "pre-commit" / ".pre-commit-config.yaml").read_text())
    repos = {r["repo"].rsplit("/", 1)[-1]: r for r in config["repos"]}
    assert set(repos) == {"gitleaks", "bandit"}
    assert all(re.fullmatch(r"v?\d+\.\d+\.\d+", r["rev"]) for r in repos.values())


def test_publish_target_isolates_one_seed_per_branch(target_build, tmp_path):
    from scripts import publish_target

    result = publish_target.build(target_build["target"], tmp_path / "publish",
                                  target_build["target"].parent / "seeds.json")
    repo = result["repo"]

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              text=True).stdout.split()

    assert set(git("ls-tree", "-r", "--name-only", "main")) >= {
        ".github/workflows/review.yml", "bitbucket-pipelines.yml", ".pre-commit-config.yaml"}
    assert len(git("rev-list", "main")) == 2  # the initial app and the CI commit
    assert git("diff", "--name-only", "main", "seed/pickle") == ["app.py"]
    assert git("diff", "--name-only", "main", "seed/safe_refactor") == ["app.py", "db.py"]
    for branch in result["branches"]:
        assert len(git("rev-list", f"main..{branch}")) == 1  # exactly one seed commit on top of main
    assert git("remote") == []  # never pushes back to work/target

    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    publish_target.push(repo, str(bare), ["seed/pickle"])
    pushed = subprocess.run(["git", "-C", str(bare), "branch"], capture_output=True, text=True).stdout
    assert "main" in pushed and "seed/pickle" in pushed


def test_publish_target_refuses_a_remote_that_is_not_empty(target_build, tmp_path):
    import pytest

    from scripts import publish_target

    result = publish_target.build(target_build["target"], tmp_path / "publish",
                                  target_build["target"].parent / "seeds.json")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    publish_target.push(result["repo"], str(bare), [])
    with pytest.raises(SystemExit, match="not empty"):
        publish_target.push(result["repo"], str(bare), [])
