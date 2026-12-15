"""Chapter 5, Topic 45: tree-sitter context: enclosing functions, callers, the context pack."""

import pytest

from reviewer.context import build_pack, callees, enclosing_function, find_callers, find_callers_tool

SOURCE = '''import os


@app.route("/x")
@login_required
def view(name):
    path = os.path.join(BASE, name)
    return helper(path).read()


def helper(path):
    def inner():
        return open(path)
    return inner()
'''


def test_enclosing_function_includes_decorators_and_finds_the_innermost():
    func = enclosing_function(SOURCE, 7)
    assert (func["name"], func["start"], func["end"]) == ("view", 4, 8)
    assert func["text"].startswith('@app.route("/x")')
    assert enclosing_function(SOURCE, 4)["name"] == "view"  # a decorator line belongs to its function
    assert enclosing_function(SOURCE, 13)["name"] == "inner"
    assert enclosing_function(SOURCE, 1) is None


def test_callees_keep_the_call_shape():
    assert callees(enclosing_function(SOURCE, 7)["node"]) == ["helper", "helper().read", "os.path.join"]


def test_pack_contains_the_source_of_the_sqli_data(target_build):
    entry = target_build["by_id"]["sqli"]
    pack = build_pack(entry["sha"], target_build["target"])
    assert 'term = request.args.get("q", "")' in pack   # the source, outside the hunk
    assert "@login_required" in pack and '@app.route("/search")' in pack
    assert ">>     sql = f\"SELECT" in pack                # the changed line, marked
    assert "db.get_db: db.py:" in pack                      # a callee signature from the repo
    assert "Removed by this commit:" in pack and "LIKE ?" in pack


def test_pack_shows_a_removed_decorator_and_stays_under_the_cap(target_build):
    entry = target_build["by_id"]["vendored"]
    pack = build_pack(entry["sha"], target_build["target"])
    assert "- @login_required" in pack and "more changed lines" in pack and len(pack) < 12_000
    small = build_pack(entry["sha"], target_build["target"], limit=500)
    assert small.startswith("# Context pack") and "[truncated:" in small and len(small) < 700


def test_find_callers_finds_the_route(target_build):
    sha = target_build["by_id"]["toctou"]["sha"]
    (hit,) = find_callers(sha, "write_summary", repo=target_build["target"])
    assert hit["file"] == "app.py" and hit["function"] == "export_summary"
    assert "write_summary(name, rows)" in hit["snippet"]
    pickle_sha = target_build["by_id"]["pickle"]["sha"]
    assert [h["function"] for h in find_callers(pickle_sha, "load_preferences", repo=target_build["target"])] == \
        ["preferences"]
    # The import line and the def line mention the name but are not calls.
    assert find_callers(target_build["base"], "write_summary", repo=target_build["target"]) == []


def test_find_callers_tool_is_read_only_and_rejects_patterns(target_build):
    sha = target_build["by_id"]["toctou"]["sha"]
    tool = find_callers_tool(sha, target_build["target"])
    assert tool.read_only and "export_summary" in tool.fn(name="write_summary")
    assert "No calls to" in tool.fn(name="search")
    with pytest.raises(ValueError):
        find_callers(sha, "--output=x", repo=target_build["target"])
