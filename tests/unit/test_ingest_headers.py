"""Unit tests for header row detection."""

import pytest

from auditor_ai.ingest.headers import HeaderError, find_header, normalize_header

RLM = chr(0x200F)


def test_english_header_on_the_first_row() -> None:
    header = find_header([["Account Code", "Account Name", "Debit", "Credit"]])
    assert header.row_index == 0
    assert dict(header.columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3}


def test_header_below_a_title_and_blank_rows() -> None:
    rows = [
        ["Sample Trading SAL - Trial Balance 31/12/2025", None, None, None],
        [None, None, None, None],
        ["Account Code", "Account Name", "Debit", "Credit"],
    ]
    assert find_header(rows).row_index == 2


def test_french_headers() -> None:
    header = find_header([["N° Compte", "Libellé", "Débit", "Crédit"]])
    assert dict(header.columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3}


def test_arabic_headers_with_bidi_marks() -> None:
    row = [f"{RLM}رقم الحساب{RLM}", "اسم الحساب", "مدين", "دائن"]
    assert dict(find_header([row]).columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3}


def test_columns_in_any_order_with_extra_columns() -> None:
    row = ["Notes", "Credit", "Debit", "Description", "Code", "Currency"]
    header = find_header([row])
    assert dict(header.columns) == {"code": 4, "name": 3, "debit": 2, "credit": 1, "currency": 5}


def test_header_text_is_normalised() -> None:
    assert normalize_header("  ACCOUNT\tCode  ") == "account code"
    assert normalize_header(None) == ""
    assert normalize_header(123) == "123"


def test_account_does_not_match_account_name() -> None:
    header = find_header([["Account", "Account Name", "Dr", "Cr"]])
    assert dict(header.columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3}


def test_ambiguous_columns_are_an_error() -> None:
    row = ["Code", "Name", "Debit", "Credit", "Debit"]  # e.g. opening and closing balances
    with pytest.raises(HeaderError, match="header row 1 has 2 columns for 'debit'"):
        find_header([row])


def test_missing_header_is_an_error() -> None:
    with pytest.raises(HeaderError, match="no header row found in the first 20 rows"):
        find_header([["a", "b", "c"], ["1", "2", "3"]])


def test_header_after_row_20_is_not_found() -> None:
    rows: list[list[object]] = [[None]] * 20 + [["Code", "Name", "Debit", "Credit"]]
    with pytest.raises(HeaderError):
        find_header(rows)


def test_partial_header_is_skipped_for_a_complete_one() -> None:
    rows = [["Code", "Name"], ["Code", "Name", "Debit", "Credit"]]
    assert find_header(rows).row_index == 1


def test_one_balance_column_is_a_layout_only_with_a_code_and_a_name() -> None:
    header = find_header([["Balance", "at 31/12/2025"], ["Code", "Name", "Balance"]])
    assert header.row_index == 1  # the first row names a balance and nothing else
    assert dict(header.columns) == {"code": 0, "name": 1, "balance": 2}
    with pytest.raises(HeaderError, match="no header row found"):
        find_header([["Name", "Balance"]])
    with pytest.raises(HeaderError, match="no header row found"):
        find_header([["Code", "Name", "Credit", "Balance"]])  # which amounts to read is unclear
