"""Chapter 2, Topic 18: the verifier is independent, and routing never drops high severity."""

import pytest

from reviewer.verifier import check, verify
from tests.helpers import finding_at, verdict


@pytest.fixture
def sqli(target_build):
    return target_build["by_id"]["sqli"]["sha"], finding_at(target_build, "sqli")


def test_verifier_sees_only_the_claim_and_code(target_build, fake_model, sqli):
    sha, finding = sqli
    client = fake_model([verdict(), verdict()])
    finding = {**finding, "reasoning": "I am very sure.", "confidence": 1.0, "recommendation": "R"}
    check(finding, sha, target_build["target"])
    request = client.requests[0]
    text = request["messages"][0]["content"]
    assert request["tool_choice"] == {"type": "tool", "name": "submit_verdict"}
    assert "tools" in request and len(request["tools"]) == 1  # only the verdict tool
    assert "I am very sure" not in text and '"recommendation"' not in text
    line = finding["line"]
    total = len(text.split('kind="code"')[1].splitlines())  # rough upper bound on lines shown
    assert f"app.py lines {line - 30}-" in text and total <= 61 + 3
    assert finding["evidence"] in text
    check(finding, sha, target_build["target"], include_reasoning=True)
    assert "I am very sure" in client.requests[1]["messages"][0]["content"]


@pytest.mark.parametrize("severity, answer, expected", [
    ("high", verdict("confirmed", 0.9), "confirmed"),
    ("high", verdict("confirmed", 0.5), "needs_human"),       # below the threshold
    ("low", verdict("rejected", 0.9), "rejected"),
    ("medium", verdict("rejected", 0.2), "rejected"),
    ("high", verdict("rejected", 0.95), "needs_human"),       # never drop high
    ("critical", verdict("rejected", 0.95), "needs_human"),   # never drop critical
    ("low", verdict("uncertain", 0.9), "needs_human"),
    ("low", "I am not sure what to say.", "needs_human"),     # no verdict at all
    ("low", verdict("maybe", 0.9), "needs_human"),            # invalid verdict
])
def test_routing(target_build, fake_model, sqli, severity, answer, expected):
    sha, finding = sqli
    fake_model([answer])
    buckets = dict(zip(["confirmed", "needs_human", "rejected"],
                       verify([{**finding, "severity": severity}], sha, target_build["target"])))
    assert [name for name, items in buckets.items() if items] == [expected]


def test_threshold_is_configurable(target_build, fake_model, sqli):
    sha, finding = sqli
    fake_model([verdict("confirmed", 0.5)])
    confirmed, _, _ = verify([finding], sha, target_build["target"], threshold=0.4)
    assert len(confirmed) == 1


def test_token_ceiling_sends_the_rest_to_a_human(target_build, fake_model, sqli):
    sha, finding = sqli
    client = fake_model([verdict()])
    confirmed, needs_human, _ = verify([finding, finding], sha, target_build["target"], max_tokens=10)
    assert len(client.requests) == 1 and len(confirmed) == 1 and len(needs_human) == 1
    assert "token ceiling" in needs_human[0]["verification"]["reason"]
