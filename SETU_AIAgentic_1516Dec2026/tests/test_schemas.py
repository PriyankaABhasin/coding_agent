"""Tests for reviewer/schemas.py: the function-level input and output contracts."""

import pytest

from reviewer.schemas import (EXAMPLE_INPUT, EXAMPLE_OUTPUT, ContractError, FunctionInput,
                              FunctionReport)


def test_input_round_trips():
    assert FunctionInput.from_json(EXAMPLE_INPUT.to_json()) == EXAMPLE_INPUT


def test_output_round_trips_and_matches_example_input():
    report = FunctionReport.from_json(EXAMPLE_OUTPUT.to_json(), source=EXAMPLE_INPUT)
    assert report == EXAMPLE_OUTPUT


def test_input_rejects_backwards_range():
    with pytest.raises(ContractError, match="end_line"):
        FunctionInput("a.py", "f", 5, 3, "x")


def test_input_names_the_missing_field():
    with pytest.raises(ContractError, match="input.code"):
        FunctionInput.from_json({"file": "a.py", "name": "f", "start_line": 1, "end_line": 2})


def test_output_rejects_unknown_kind():
    bad = {"file": "app.py", "name": "get_user", "vulnerabilities": [{"kind": "bad vibes", "lines": [11]}]}
    with pytest.raises(ContractError, match="kind"):
        FunctionReport.from_json(bad)


def test_output_rejects_line_outside_function():
    bad = {"file": "app.py", "name": "get_user", "vulnerabilities": [{"kind": "xss", "lines": [99]}]}
    with pytest.raises(ContractError, match="outside"):
        FunctionReport.from_json(bad, source=EXAMPLE_INPUT)


def test_no_vulnerabilities_is_valid():
    ok = FunctionReport.from_json({"file": "app.py", "name": "get_user", "vulnerabilities": []})
    assert ok.vulnerabilities == []
