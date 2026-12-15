"""Chapter 6, Topic 57: cost_report totals a fixed spans file (one Temporal review with a retry, one in-process)."""

import json
from pathlib import Path

import pytest

from scripts import cost_report

FIXTURE = Path(__file__).parent / "data" / "spans_fixture.jsonl"
# model-a: $3 in / $15 out per million tokens; model-b is left unpriced.
PRICING = {"models": {"model-a": {"input_per_million": 3.0, "output_per_million": 15.0},
                      "model-b": {"input_per_million": None, "output_per_million": None}}}


@pytest.fixture
def reviews():
    return cost_report.report(cost_report.load_spans(FIXTURE), cost_report.since_date("2026-12-01"), PRICING)


def test_per_review_cost_time_steps_and_retries(reviews):
    (booking, sqli), shares = reviews
    assert (booking["seed"], booking["status"], booking["wall_s"]) == ("booking_race", "complete", 120.0)
    # plan 1000/100 + failed attempt 2000/200 + two calls 1000/100 + verify 300/30, all model-a
    assert booking["cost"].usd == pytest.approx((5300 * 3 + 530 * 15) / 1e6)
    assert (booking["cost"].tokens_in, booking["cost"].missing) == (5800, 550)  # compliance: model-b
    assert booking["retries"] == 1
    assert booking["retry_cost"].usd == pytest.approx((2000 * 3 + 200 * 15) / 1e6)
    assert booking["specialists"] == {"security": (2, "submitted"), "compliance": (1, "max_steps")}
    assert booking["per_owner"]["security"].tokens_in == 2000  # the retry is not counted here
    assert sqli["retries"] == 0 and sqli["cost"].usd == pytest.approx((500 * 3 + 50 * 15) / 1e6)
    assert shares["security"].tokens_in == 2400 and shares["planner"].tokens_in == 1100


def test_printed_report(reviews, capsys):
    cost_report.print_report(*reviews)
    out = capsys.readouterr().out
    assert "compliance: 1 steps, stop max_steps, price missing (500 in / 50 out tokens)" in out
    assert "retries: 1 extra attempt(s), $0.0090" in out
    assert "Share of tokens" in out  # one unpriced model: dollars are not comparable
    assert "Most expensive: seed booking_race" in out


def test_since_filters_and_cli(tmp_path, capsys):
    pricing = tmp_path / "pricing.json"
    pricing.write_text(json.dumps(PRICING))
    assert cost_report.main(["--since", "2026-12-02", "--spans", str(FIXTURE), "--pricing", str(pricing)]) == 0
    assert "No reviews in that window." in capsys.readouterr().out


def test_pricing_template_has_no_prices():
    template = json.loads((Path(__file__).parents[1] / "config" / "pricing.json").read_text())
    assert "_comment" in template
    assert all(v is None for prices in template["models"].values() for v in prices.values())
