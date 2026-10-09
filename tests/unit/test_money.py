"""Unit tests for monetary helpers."""

from decimal import Decimal

import pytest

from auditor_ai.domain.money import to_cents


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2.345", "2.34"),  # half rounds to the even neighbour
        ("2.355", "2.36"),
        ("-2.345", "-2.34"),
        ("2.3451", "2.35"),  # above half rounds up
        ("100", "100.00"),
        ("0.005", "0.00"),
        ("0.015", "0.02"),
    ],
)
def test_to_cents_uses_bankers_rounding(value: str, expected: str) -> None:
    assert to_cents(Decimal(value)) == Decimal(expected)


def test_to_cents_always_has_two_places() -> None:
    assert to_cents(Decimal("7")).as_tuple().exponent == -2
