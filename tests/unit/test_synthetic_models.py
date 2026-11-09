"""Unit tests for the fixture ground-truth contract."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from auditor_ai.ingest import ENGLISH, FRENCH_POINT, FRENCH_SPACE, IngestOptions
from auditor_ai.synthetic import FixtureTruth, IngestSpec, Outcome, Proposal

BASE: dict[str, Any] = {
    "name": "tb_demo",
    "description": "two accounts",
    "provenance": "written by hand for this test; no client data",
    "file": "tb_demo.csv",
    "entity": "Demo SAL",
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "mappings": {"512": "sofp.cash_and_cash_equivalents", "101": "sofp.issued_capital"},
    "outcome": "ready",
    "figures": {
        "assets": "100.00",
        "liabilities": "0.00",
        "profit": "0.00",
        "equity_including_profit": "100.00",
    },
}


def truth(**overrides: Any) -> dict[str, Any]:
    return {**BASE, **overrides}


def test_minimal_truth_validates_with_defaults() -> None:
    model = FixtureTruth.model_validate(truth())
    assert model.outcome is Outcome.READY
    assert model.period_start == date(2025, 1, 1)
    assert model.figures is not None
    assert model.figures.assets == Decimal("100.00")
    assert model.ingest == IngestSpec()
    assert model.unmapped == ()
    assert model.acceptable == {}
    assert model.proposals == {}
    assert model.prior_year is None
    assert model.split == "dev"


def test_split_is_dev_or_held_out() -> None:
    assert FixtureTruth.model_validate(truth(split="held_out")).split == "held_out"
    with pytest.raises(ValidationError, match="split"):
        FixtureTruth.model_validate(truth(split="test"))


# --- Quoted scalars only ------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "yaml_type"),
    [
        ({"mappings": {701: "pl.revenue"}}, "int"),
        ({"period_start": date(2025, 1, 1)}, "date"),
        ({"figures": {**BASE["figures"], "assets": 100.0}}, "float"),
        ({"figures": {**BASE["figures"], "profit": 0}}, "int"),
        ({"name": 5}, "int"),
        ({"unmapped": [999]}, "int"),
        ({"acknowledged": [1.5], "prior_year": "tb_prior"}, "float"),
        ({"description": True}, "bool"),
    ],
)
def test_unquoted_scalars_are_rejected_not_coerced(
    overrides: dict[str, Any], yaml_type: str
) -> None:
    with pytest.raises(
        ValidationError, match=f"must be a quoted string in the YAML file, got {yaml_type}"
    ):
        FixtureTruth.model_validate(truth(**overrides))


def test_amount_is_a_signed_decimal_from_text() -> None:
    loss = {**BASE["figures"], "profit": "-250.50"}
    model = FixtureTruth.model_validate(truth(figures=loss))
    assert model.figures is not None
    assert model.figures.profit == Decimal("-250.50")


@pytest.mark.parametrize("bad", ["abc", "NaN", "Infinity", ""])
def test_amount_text_must_be_a_finite_number(bad: str) -> None:
    with pytest.raises(ValidationError):
        FixtureTruth.model_validate(truth(figures={**BASE["figures"], "assets": bad}))


def test_confidence_is_a_plain_number_not_text() -> None:
    assert Proposal(line="pl.revenue").confidence == 0.97
    assert Proposal(line="pl.revenue", confidence=0.5).confidence == 0.5
    with pytest.raises(ValidationError):
        Proposal.model_validate({"line": "pl.revenue", "confidence": "0.5"})


# --- Structure --------------------------------------------------------------------


def test_extra_keys_are_rejected() -> None:
    with pytest.raises(ValidationError, match="extra"):
        FixtureTruth.model_validate(truth(expected_figure="100"))


@pytest.mark.parametrize("name", ["Tb-Demo", "9tb", "tb demo", "tb.truth"])
def test_name_must_be_a_simple_identifier(name: str) -> None:
    with pytest.raises(ValidationError, match="lowercase letters, digits and underscores"):
        FixtureTruth.model_validate(truth(name=name))


def test_period_start_after_end_is_rejected() -> None:
    with pytest.raises(ValidationError, match="period_start is after period_end"):
        FixtureTruth.model_validate(truth(period_start="2026-01-01"))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"figures": None}, "a ready fixture needs figures"),
        ({"failing_gates": ["tb_balanced"]}, "a ready fixture has no failing_gates"),
        ({"outcome": "blocked", "figures": None}, "a blocked fixture needs failing_gates"),
        (
            {"outcome": "blocked", "failing_gates": ["statements_built"]},
            "a blocked fixture has no figures",
        ),
        (
            {"outcome": "ingest_error", "figures": None},
            "an ingest_error fixture needs expected_errors",
        ),
        (
            {"outcome": "ingest_error", "expected_errors": ["unbalanced"]},
            "an ingest_error fixture has no figures",
        ),
        (
            {"expected_gate_details": ["not built"]},
            "only a blocked fixture has expected_gate_details",
        ),
    ],
)
def test_outcome_and_expectations_must_agree(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        FixtureTruth.model_validate(truth(**overrides))


def test_blocked_and_ingest_error_shapes_validate() -> None:
    blocked = FixtureTruth.model_validate(
        truth(
            outcome="blocked",
            figures=None,
            failing_gates=["statements_built"],
            expected_gate_details=["more than one currency"],
        )
    )
    assert blocked.failing_gates == ("statements_built",)
    assert blocked.expected_gate_details == ("more than one currency",)
    failed = FixtureTruth.model_validate(
        truth(outcome="ingest_error", figures=None, expected_errors=["does not balance"])
    )
    assert failed.expected_errors == ("does not balance",)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"unmapped": ["512"]}, "accounts both mapped and unmapped: 512"),
        ({"acceptable": {"999": ["pl.revenue"]}}, "acceptable for accounts without a mapping: 999"),
        (
            {"proposals": {"999": {"line": "pl.revenue"}}},
            "proposals for accounts without a mapping",
        ),
        ({"expected_flags": {"512": ["RULE: "]}}, "expected_flags for accounts without a proposal"),
    ],
)
def test_account_cross_references_must_resolve(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        FixtureTruth.model_validate(truth(**overrides))


def test_proposals_and_flags_validate_together() -> None:
    model = FixtureTruth.model_validate(
        truth(
            proposals={"512": {"line": "pl.revenue", "confidence": 0.99}},
            expected_flags={"512": ["RULE: "]},
            acceptable={"101": ["sofp.other_reserves"]},
        )
    )
    assert model.proposals["512"].line == "pl.revenue"
    assert model.expected_flags["512"] == ("RULE: ",)
    assert model.acceptable["101"] == ("sofp.other_reserves",)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"acknowledged": ["pl.revenue"]}, "need a prior_year"),
        ({"unacknowledged_moves": ["pl.revenue"]}, "need a prior_year"),
        ({"prior_year": "tb_demo"}, "cannot be its own prior year"),
    ],
)
def test_prior_year_references(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        FixtureTruth.model_validate(truth(**overrides))


# --- Ingest options -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({}, IngestOptions()),
        ({"currency": "USD"}, IngestOptions(currency="USD")),
        (
            {"currency": "LBP", "number_format": "1 234,50", "encoding": "cp1256"},
            IngestOptions(currency="LBP", number_format=FRENCH_SPACE, encoding="cp1256"),
        ),
        (
            {"number_format": "1.234,50", "sheet": "TB", "detect_parent_accounts": False},
            IngestOptions(number_format=FRENCH_POINT, sheet="TB", detect_parent_accounts=False),
        ),
        ({"number_format": "1,234.50"}, IngestOptions(number_format=ENGLISH)),
    ],
)
def test_ingest_spec_becomes_ingest_options(spec: dict[str, Any], expected: IngestOptions) -> None:
    assert IngestSpec.model_validate(spec).options() == expected


@pytest.mark.parametrize(
    "spec",
    [
        {"number_format": "english"},
        {"encoding": "latin-1"},
        {"currency": "usd"},
        {"currency": "XXX"},
        {"sheet": 1},
    ],
)
def test_ingest_spec_rejects_unknown_values(spec: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        IngestSpec.model_validate(spec)
