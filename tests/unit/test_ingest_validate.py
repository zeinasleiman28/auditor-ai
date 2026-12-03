"""The checks kept apart from finding the columns (``ingest/validate.py``, ADR 0019).
Every code and figure is fabricated."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from auditor_ai.domain import TrialBalanceRow
from auditor_ai.ingest.validate import (
    ALL,
    answer_from,
    balance_column,
    is_balance_title,
    not_candidates,
    set_aside,
    summary_candidates,
)
from auditor_ai.web.state import ImportForm


def row(code: str, debit: int = 0, credit: int = 0, currency: str = "USD") -> TrialBalanceRow:
    return TrialBalanceRow(
        account_code=code,
        account_name=f"Account {code}",
        debit=Decimal(debit),
        credit=Decimal(credit),
        currency=currency,
    )


def test_the_answer_is_read_from_text() -> None:
    assert answer_from(None) is None
    assert answer_from("  ") is None
    assert answer_from("All") == ALL
    assert answer_from("none") == frozenset()
    assert answer_from(" 1000, 4000 ,") == frozenset({"1000", "4000"})


def test_a_code_that_starts_other_codes_is_a_candidate_whatever_its_balance() -> None:
    rows = [row("5", 300), row("512", 200), row("53", 150), row("101", credit=650)]
    (five,) = summary_candidates(rows)
    assert (five.code, five.padded, five.equals, five.heading, five.under) == (
        "5",
        False,
        False,
        False,
        2,
    )


def test_a_padded_code_is_a_candidate_only_when_it_equals_the_codes_under_it() -> None:
    equal = [row("1000", 300), row("1100", 100), row("1200", 200), row("4100", credit=600)]
    (padded,) = summary_candidates(equal)
    assert (padded.code, padded.padded, padded.equals, padded.under) == ("1000", True, True, 2)
    # An ordinary account that ends in zero beside its neighbours is not asked about.
    ordinary = [row("5120", 50), row("5121", 100), row("5122", 200), row("101", credit=350)]
    assert summary_candidates(ordinary) == ()


def test_padded_levels_are_found_from_the_lowest_up() -> None:
    rows = [
        row("1000", 300),
        row("1100", 300),
        row("1110", 100),
        row("1120", 200),
        row("4110", credit=900),
    ]
    assert [c.code for c in summary_candidates(rows)] == ["1000", "1100"]


def test_candidates_are_looked_for_inside_one_currency() -> None:
    rows = [row("51", 5), row("512", 9, currency="LBP"), row("101", credit=5)]
    assert summary_candidates(rows) == ()


def test_only_the_candidates_the_reviewer_named_are_set_aside() -> None:
    rows = [row("5", 300), row("512", 300), row("4", credit=300), row("401", credit=300)]
    candidates = summary_candidates(rows)
    assert set_aside(candidates, None) == set()
    assert set_aside(candidates, ALL) == {("5", "USD"), ("4", "USD")}
    assert set_aside(candidates, frozenset({"5"})) == {("5", "USD")}
    assert not_candidates(candidates, frozenset({"5", "512"})) == 1
    assert not_candidates(candidates, ALL) == 0


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Balance", True),
        ("Bal LL", True),
        ("Solde", True),
        ("الرصيد", True),
        ("DB Bal LL", False),  # a side: it is half of a pair, not a balance by itself
        ("Opening balance", False),
        ("Debit", False),
        (None, False),
    ],
)
def test_a_title_that_names_a_balance_with_no_side(title: object, expected: bool) -> None:
    assert is_balance_title(title) is expected


def test_the_balance_column_is_the_one_not_read_beside_a_debit_and_a_credit() -> None:
    titles = ["Code", "Name", "Debit", "Credit", "Balance"]
    used = {"code": 0, "name": 1, "debit": 2, "credit": 3}
    assert balance_column(titles, used) == 4
    assert balance_column(titles, {"code": 0, "name": 1, "balance": 4}) is None
    assert balance_column([*titles, "Bal USD"], used) is None  # two: neither is compared


def test_an_approved_total_must_be_an_amount() -> None:
    assert ImportForm(file_name="tb.csv", approved_total_debit="900000.50").approved_total_debit
    for wrong in ("nine", "NaN", "Infinity"):
        with pytest.raises(ValidationError):
            ImportForm(file_name="tb.csv", approved_total_credit=wrong)
