"""Unit tests for parsing amounts from spreadsheet cells (ADR 0002)."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from auditor_ai.ingest.amounts import (
    ENGLISH,
    FRENCH_POINT,
    FRENCH_SPACE,
    AmountError,
    NumberFormat,
    float_tolerance,
    parse_amount,
)

D = Decimal


def parse(raw: object, fmt: NumberFormat = ENGLISH, minor_unit: int = 2) -> Decimal:
    value, notes = parse_amount(raw, number_format=fmt, minor_unit=minor_unit)
    assert notes == []
    return value


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "0"),
        ("", "0"),
        ("   ", "0"),
        ("-", "0"),
        ("0", "0"),
        ("1234.50", "1234.50"),
        ("1,234.50", "1234.50"),
        ("1,234,567", "1234567"),
        ("  12.5 ", "12.5"),
        ("(500)", "-500"),
        ("(1,234.56)", "-1234.56"),
        ("-500.25", "-500.25"),
        (42, "42"),
        (-7, "-7"),
        (D("3.33"), "3.33"),
    ],
)
def test_english_format(raw: object, expected: str) -> None:
    assert parse(raw) == D(expected)


@pytest.mark.parametrize(
    ("raw", "fmt", "expected"),
    [
        ("1 234,50", FRENCH_SPACE, "1234.50"),
        ("1\u00a0234,50", FRENCH_SPACE, "1234.50"),  # no-break space, as Excel FR exports
        ("1\u202f234\u202f567", FRENCH_SPACE, "1234567"),  # narrow no-break space
        ("(1 234,50)", FRENCH_SPACE, "-1234.50"),
        ("1.234,50", FRENCH_POINT, "1234.50"),
        ("1.234.567", FRENCH_POINT, "1234567"),
        ("12,5", FRENCH_POINT, "12.5"),
    ],
)
def test_french_formats(raw: str, fmt: NumberFormat, expected: str) -> None:
    assert parse(raw, fmt) == D(expected)


@pytest.mark.parametrize(
    ("raw", "fmt"),
    [
        ("1,23,4", ENGLISH),  # malformed grouping: not silently 1234
        ("1,2345", ENGLISH),
        ("1.234,50", ENGLISH),  # French number in an English file
        ("1,234.50", FRENCH_POINT),  # English number in a French file
        ("1 234.50", FRENCH_SPACE),
        ("$100", ENGLISH),
        ("100 USD", ENGLISH),
        ("LL 1,000", ENGLISH),
        ("1e5", ENGLISH),
        ("1,234.5e3", ENGLISH),  # the demo attack: scientific notation behind a grouped number
        ("abc", ENGLISH),
        ("12a", ENGLISH),
        ("=SUM(A1:A3)", ENGLISH),
        ("--5", ENGLISH),
        ("(5", ENGLISH),
        ("NaN", ENGLISH),
        ("Infinity", ENGLISH),
    ],
)
def test_text_that_is_not_an_amount_is_rejected(raw: str, fmt: NumberFormat) -> None:
    with pytest.raises(AmountError, match="not an amount in format"):
        parse_amount(raw, number_format=fmt, minor_unit=2)


@pytest.mark.parametrize("raw", [True, False, [1], object(), b"100"])
def test_non_amount_types_are_rejected(raw: object) -> None:
    with pytest.raises(AmountError, match="not an amount"):
        parse_amount(raw, minor_unit=2)


@pytest.mark.parametrize(
    "raw", [float("nan"), float("inf"), float("-inf"), D("NaN"), D("Infinity")]
)
def test_non_finite_numbers_are_rejected(raw: object) -> None:
    with pytest.raises(AmountError, match="not a finite amount"):
        parse_amount(raw, minor_unit=2)


# --- Minor units -------------------------------------------------------------


@pytest.mark.parametrize("raw", ["100.005", D("100.005"), "1,000.123"])
def test_more_decimals_than_the_minor_unit_is_an_error(raw: object) -> None:
    with pytest.raises(AmountError, match="more than 2 decimal place"):
        parse_amount(raw, minor_unit=2)


def test_three_decimal_currency_accepts_three_places() -> None:
    assert parse("100.005", minor_unit=3) == D("100.005")


def test_zero_decimal_currency_rejects_decimals() -> None:
    with pytest.raises(AmountError, match="more than 0 decimal place"):
        parse_amount("100.5", minor_unit=0)
    assert parse("1,000", minor_unit=0) == D("1000")


def test_trailing_zeros_do_not_count_as_extra_places() -> None:
    assert parse("100.500", minor_unit=2) == D("100.5")


# --- Floats from Excel (I1) -------------------------------------------------


@pytest.mark.parametrize(("raw", "expected"), [(100.1, "100.1"), (0.1, "0.1"), (1234.5, "1234.5")])
def test_clean_floats_use_their_shortest_representation(raw: float, expected: str) -> None:
    assert parse(raw) == D(expected)


def test_float_artefact_is_rounded_with_a_note() -> None:
    value, notes = parse_amount(0.1 + 0.2, minor_unit=2)  # 0.30000000000000004
    assert value == D("0.30")
    assert notes == [
        "Excel value 0.30000000000000004 rounded to 0.30 (binary floating-point artefact)"
    ]


def test_float_with_a_genuine_extra_decimal_is_an_error() -> None:
    with pytest.raises(AmountError, match="more than 2 decimal place"):
        parse_amount(100.005, minor_unit=2)


def test_float_just_outside_the_tolerance_is_an_error() -> None:
    with pytest.raises(AmountError, match="more than 2 decimal place"):
        parse_amount(0.30000001, minor_unit=2)


# --- Floats at LBP scale (relative tolerance) --------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (89_500 * 1_234_567.89, "110493826155.00"),  # USD converted to LBP in Excel
        (150_000_000_000.10 + 0.20, "150000000000.30"),
        (4_475_000_000.07 + 1_000_000_000.11, "5475000000.18"),
    ],
)
def test_lbp_scale_float_artefact_is_rounded_with_a_note(raw: float, expected: str) -> None:
    value, notes = parse_amount(raw, minor_unit=2)
    assert value == D(expected)
    assert notes == [f"Excel value {raw!r} rounded to {expected} (binary floating-point artefact)"]


def test_lbp_scale_float_with_a_genuine_extra_decimal_is_an_error() -> None:
    with pytest.raises(AmountError, match="more than 2 decimal place"):
        parse_amount(150_000_000_000.005, minor_unit=2)


def test_float_too_large_to_hold_the_minor_unit_is_an_error() -> None:
    # Above 2**43 (about 8.8e12) a double cannot hold a tenth of a cent, so
    # rounding 9000000000000.299 could pick the wrong cent.
    with pytest.raises(AmountError, match="too large to hold 2 decimal place"):
        parse_amount(9_000_000_000_000.10 + 0.20, minor_unit=2)


def test_cancellation_artefact_is_an_error_not_a_rounding() -> None:
    # 0.01 left over from two huge numbers: the error is relative to the operands.
    with pytest.raises(AmountError, match="more than 2 decimal place"):
        parse_amount(100_000_000_000.0 - 99_999_999_999.99, minor_unit=2)


@pytest.mark.parametrize(
    ("clean", "places", "expected"),
    [
        ("0.30", 2, "1e-9"),  # floor near zero
        ("500000000.00", 2, "0.000500000000"),  # relative: 1e-12 of the amount
        ("1000000000000000.00", 2, "0.001"),  # capped at a tenth of a cent
        ("1000000000000000.000", 3, "0.0001"),  # KWD: a tenth of a fils
        ("1000000000000000", 0, "0.1"),  # JPY: a tenth of a yen
    ],
)
def test_float_tolerance(clean: str, places: int, expected: str) -> None:
    assert float_tolerance(D(clean), places) == D(expected)


@given(
    st.integers(min_value=0, max_value=10**14),
    st.integers(min_value=0, max_value=10**14),
)
def test_excel_sum_of_two_lbp_amounts_parses_to_the_exact_sum(a: int, b: int) -> None:
    # Amounts up to 1e12 LBP, given in cents, added the way Excel does: as doubles.
    value, _ = parse_amount(a / 100 + b / 100, minor_unit=2)
    assert value == D(a + b).scaleb(-2)


def test_floats_sum_exactly_once_parsed() -> None:
    total = sum((parse(x) for x in [0.1, 0.2]), D(0))
    assert total == D("0.3")
