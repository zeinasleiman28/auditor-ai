"""Unit tests for monetary helpers."""

from decimal import Decimal

import pytest

from auditor_ai.domain.money import minor_unit, to_cents, to_minor_unit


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


@pytest.mark.parametrize(
    ("currency", "value", "expected"),
    [
        ("USD", "7", "7.00"),
        ("LBP", "89500000.005", "89500000.00"),
        ("KWD", "1.0004", "1.000"),
        ("KWD", "1.0045", "1.004"),  # half to even, at the fils
        ("KWD", "1.0055", "1.006"),
        ("JPY", "100.5", "100"),
        ("JPY", "101.5", "102"),
    ],
)
def test_to_minor_unit_uses_the_currency_minor_unit(
    currency: str, value: str, expected: str
) -> None:
    rounded = to_minor_unit(Decimal(value), currency)
    assert rounded == Decimal(expected)
    assert rounded.as_tuple().exponent == -minor_unit(currency)


def test_to_minor_unit_refuses_an_unknown_currency() -> None:
    with pytest.raises(ValueError, match="currency 'XYZ' is not supported"):
        to_minor_unit(Decimal(1), "XYZ")


@pytest.mark.parametrize(
    ("currency", "places"),
    [
        ("USD", 2),
        ("LBP", 2),
        ("EUR", 2),
        ("JPY", 0),
        ("KWD", 3),
        ("BHD", 3),
        ("OMR", 3),
        ("JOD", 3),
    ],
)
def test_minor_units(currency: str, places: int) -> None:
    assert minor_unit(currency) == places


def test_unknown_currency_has_no_default_minor_unit() -> None:
    with pytest.raises(ValueError, match="currency 'XYZ' is not supported"):
        minor_unit("XYZ")
