"""Chapter 2, Topic 15: the planner is one forced call, and the code distrusts it."""

from reviewer.planner import changed_files, plan_review, routing_rules
from tests.helpers import bad_request, tool_turn


def plan_turn(specialists, briefs=None):
    return tool_turn("submit_plan", {"specialists": specialists, "briefs": briefs or {}})


def test_one_forced_tool_call(target_build, fake_model):
    client = fake_model([plan_turn(["security"], {"security": "Look at /search."})])
    plan = plan_review(target_build["by_id"]["safe_refactor"]["sha"], target_build["target"])
    assert len(client.requests) == 1
    request = client.requests[0]
    assert request["tool_choice"] == {"type": "tool", "name": "submit_plan"}
    assert len(request["messages"][0]["content"]) < 4300  # message + 4,000 diff chars
    assert plan["specialists"] == ["security"] and plan["briefs"]["security"] == "Look at /search."


def test_unknown_specialists_are_dropped(target_build, fake_model):
    fake_model([plan_turn(["security", "performance", "legal"])])
    plan = plan_review(target_build["by_id"]["safe_refactor"]["sha"], target_build["target"])
    assert plan["specialists"] == ["security"]
    assert plan["dropped"] == ["performance", "legal"]


def test_rules_add_what_the_planner_forgot(target_build, fake_model):
    fake_model([plan_turn([])])  # under-delegation: the model picked nobody
    plan = plan_review(target_build["by_id"]["pii_log"]["sha"], target_build["target"])
    assert plan["specialists"] == ["security", "compliance"]
    assert plan["added_by_rules"] == ["security", "compliance"]
    assert all(plan["briefs"][name] for name in plan["specialists"])


def test_routing_rules_on_the_seeds(target_build):
    from reviewer.tools import make_tools

    def rules(seed):
        sha = target_build["by_id"][seed]["sha"]
        diff = next(t for t in make_tools(sha, target_build["target"], caps=False)
                    if t.name == "get_diff").fn()
        return routing_rules(diff)

    assert rules("safe_refactor") == ["security"]
    assert rules("pii_log") == ["security", "compliance"]
    assert rules("secret") == ["security", "compliance"]
    assert changed_files("diff --git a/x.md b/x.md\n") == ["x.md"]
    assert routing_rules("diff --git a/README.md b/README.md\n+just words\n") == []


def test_models_that_refuse_forced_tool_choice_get_auto(target_build, fake_model):
    refusal = bad_request("tool_choice: type 'tool' is not supported for this model")
    client = fake_model([refusal, plan_turn(["security"])])
    plan = plan_review(target_build["by_id"]["sqli"]["sha"], target_build["target"])
    assert client.requests[1]["tool_choice"] == {"type": "auto"}
    assert "security" in plan["specialists"]


def test_no_plan_at_all_still_routes_by_rules(target_build, fake_model):
    fake_model(["I would suggest a security review."])
    plan = plan_review(target_build["by_id"]["secret"]["sha"], target_build["target"])
    assert plan["specialists"] == ["security", "compliance"]
