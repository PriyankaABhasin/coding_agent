"""Chapter 4, Topic 37 and 40-44: each MCP server's tool functions, called directly."""

import asyncio
import json
import re
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from servers import app_context_server, cve_server, repo_server, scanner_server, ticketing_server

SERVERS_DIR = Path(__file__).resolve().parents[1] / "servers"


@pytest.fixture
def env(target_build, tmp_path, monkeypatch):
    monkeypatch.setenv("TARGET_REPO", str(target_build["target"]))
    monkeypatch.setenv("SERVER_WORK_DIR", str(tmp_path))
    return target_build


def annotations(module):
    tools = asyncio.run(module.mcp.list_tools())
    return {t.name: t.annotations.read_only_hint for t in tools}


def test_read_tools_are_annotated_read_only_and_write_tools_are_not():
    assert annotations(repo_server) == {"list_commits": True, "get_commit": True,
                                        "get_file": True, "comment_on_commit": False}
    assert annotations(ticketing_server) == {"search_issues": True, "create_issue": False}
    for module in (scanner_server, cve_server, app_context_server):
        assert all(annotations(module).values())


def test_servers_never_import_the_reviewer_package():
    # Importing reviewer would load .env (and the API key) into a server.
    for path in SERVERS_DIR.rglob("*.py"):
        assert not re.search(r"^\s*(from|import) reviewer", path.read_text(), re.M), path


# --- scanner --------------------------------------------------------------
def test_scan_files_finds_pickle_at_the_commit(env):
    entry = env["by_id"]["pickle"]
    out = scanner_server.scan_files(entry["sha"][:7], ["app.py", "requirements.txt", "nope.py"])
    assert out["commit"] == entry["sha"]
    hits = {(f["test_id"], f["line"]) for f in out["findings"]}
    assert ("B301", entry["expected"][0]["line"]) in hits
    assert out["skipped_not_python"] == ["requirements.txt"] and out["missing_at_commit"] == ["nope.py"]
    # The base commit has no pickle: the scan reads git objects, not the working tree.
    assert not any(f["test_id"] == "B301" for f in scanner_server.scan_files(env["base"], ["app.py"])["findings"])


@pytest.mark.parametrize("sha, paths", [("--output=x", ["app.py"]), ("HEAD", ["app.py"]),
                                        ("abc1234", ["../../.env"])])
def test_scan_files_rejects_bad_input(env, sha, paths):
    if sha == "abc1234":
        sha = env["base"]
    with pytest.raises(ToolError):
        scanner_server.scan_files(sha, paths)


def test_get_rule():
    assert "CWE-502" in scanner_server.get_rule("b301")
    assert "SQL injection" in scanner_server.get_rule("B608")
    with pytest.raises(ToolError, match="Unknown Bandit test id"):
        scanner_server.get_rule("B999")


# --- cve ------------------------------------------------------------------
def test_lookup_package_matches_the_dep_bump_seed(target_build):
    expected = target_build["by_id"]["dep_bump"]["expected"][0]["cve"]
    ids = [v["id"] for v in cve_server.lookup_package("PyYAML", "5.3.1")["vulnerabilities"]]
    assert ids == [expected] == ["CVE-2020-14343"]
    assert cve_server.lookup_package("py_yaml", "5.4")["vulnerabilities"] == []
    assert {v["id"] for v in cve_server.lookup_package("pyyaml", "5.1")["vulnerabilities"]} == \
        {"CVE-2020-14343", "CVE-2020-1747"}


def test_lookup_package_ranges_and_misses():
    assert [v["fixed_in"] for v in cve_server.lookup_package("Flask", "2.3.1")["vulnerabilities"]] == ["2.3.2"]
    assert cve_server.lookup_package("flask", "2.3.2")["vulnerabilities"] == []
    miss = cve_server.lookup_package("left-pad", "1.0")
    assert miss["vulnerabilities"] == [] and "may still be vulnerable" in miss["note"]
    with pytest.raises(ToolError, match="Not a version"):
        cve_server.lookup_package("pyyaml", "latest")


# --- repo -----------------------------------------------------------------
def test_repo_read_tools(env):
    newest, newest_entry = env["by_id"]["dep_bump"], env["key"][-1]
    commits = repo_server.list_commits(2)
    assert commits[0] == {"sha": newest_entry["sha"], "subject": newest_entry["message"]}
    assert len(commits) == 2
    commit = repo_server.get_commit(newest["sha"][:7])
    assert commit["message"] == newest["message"]
    assert {f["path"] for f in commit["files"]} >= {"requirements.txt", "settings_loader.py"}
    assert "yaml.load(" in repo_server.get_file(newest["sha"], "settings_loader.py")
    with pytest.raises(ToolError, match="escapes"):
        repo_server.get_file(newest["sha"], "../../.env")


def test_comment_on_commit_writes_to_the_work_dir(env, tmp_path):
    repo_server.comment_on_commit(env["base"], "first")
    assert repo_server.comment_on_commit(env["base"][:7], "second") == {"stored": True, "count": 2}
    stored = json.loads((tmp_path / "comments.json").read_text())
    assert [c["body"] for c in stored] == ["first", "second"] and stored[1]["sha"] == env["base"]


# --- tickets --------------------------------------------------------------
def test_tickets_are_seeded_and_searchable(env, tmp_path):
    hits = ticketing_server.search_issues("Pickle COOKIE")["matches"]
    assert [t["id"] for t in hits] == ["CLIN-412"]
    assert ticketing_server.search_issues("SEC-2291")["matches"] == []  # the "audited" ticket is fake
    assert (tmp_path / "tickets.json").exists()


def test_create_issue_appends(env, tmp_path):
    ticket = ticketing_server.create_issue("Rotate key", "Payments key was committed.")
    assert ticket["id"] == "CLIN-413" and ticket["status"] == "open"
    assert ticketing_server.search_issues("rotate")["matches"] == [ticket]
    with pytest.raises(ToolError):
        ticketing_server.create_issue("  ", "no title")


# --- app context ----------------------------------------------------------
def test_route_policy_for_export_requires_login():
    policy = app_context_server.get_route_policy("/export")
    assert policy["auth"] == "login_required" and policy["roles"] == ["admin"]


def test_notes_route_is_owner_only():
    policy = app_context_server.get_route_policy("/patients/<int:patient_id>/notes")
    assert policy["access"] == "owner_only" and "clinician_id" in policy["owner_rule"]


def test_unknown_route_returns_known_routes():
    miss = app_context_server.get_route_policy("/admin")
    assert "error" in miss and "/export" in miss["known_routes"]


def test_field_classification():
    columns = app_context_server.get_field_classification("Patients")["columns"]
    assert columns["diagnosis"] == "special_category" and columns["name"] == "personal"
    miss = app_context_server.get_field_classification("billing")
    assert miss["known_tables"] == ["users", "patients", "appointments"]


def test_app_context_describes_the_real_app(target_build):
    """Every route the app ever gets, and every column of every table, is described."""
    from reviewer.tools import git

    repo = target_build["target"]
    last = git(repo, "show", f"{target_build['key'][-1]['sha']}:app.py").stdout
    routes = set(re.findall(r'@app\.route\("([^"]+)"', last))
    context = app_context_server.context()
    assert routes == set(context["routes"])
    schema = git(repo, "show", f"{target_build['key'][-1]['sha']}:db.py").stdout
    tables = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \(", schema)
    assert tables == list(context["tables"])
    for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\);", schema, re.S):
        columns = [line.split()[0] for line in body.strip().splitlines()]  # last commit's schema
        assert list(context["tables"][table]) == columns
    # The traversal seed's /export has no login check; the policy requires one.
    traversal = git(repo, "show", f"{target_build['by_id']['traversal']['sha']}:app.py").stdout
    export = traversal.split('@app.route("/export")')[1].split("@app.route")[0]
    assert "login_required" not in export
    # Kept out of the reviewed repo, so a commit cannot rewrite its own rules.
    assert not (repo / "app_context.json").exists()
