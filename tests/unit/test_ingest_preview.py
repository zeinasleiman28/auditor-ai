"""The preview the import screen shows: every worksheet described, nothing decided."""

from pathlib import Path

import pytest

from auditor_ai.ingest import IngestError, preview_file, reader
from auditor_ai.ingest.headers import guess_header
from auditor_ai.ingest.preview import CELL_TEXT_MAX, PREVIEW_COLUMNS, PREVIEW_ROWS, SheetKind
from workbooks import NOTES, multi_sheet, save, signed_rows, tb_rows, workbook

RLO = chr(0x202E)
SYNTHETIC = Path(__file__).parents[2] / "data" / "synthetic"


def kinds(path: Path) -> dict[str, str]:
    return {sheet.name: sheet.kind.value for sheet in preview_file(path).sheets}


def test_every_sheet_is_described_and_the_one_trial_balance_is_suggested(tmp_path: Path) -> None:
    preview = preview_file(multi_sheet(tmp_path / "client.xlsx"))
    assert preview.workbook is True
    assert [(s.name, s.kind, s.hidden) for s in preview.sheets] == [
        ("Cover", SheetKind.OTHER, False),
        ("TB 2025", SheetKind.TABLE, False),
        ("Empty", SheetKind.EMPTY, False),
        ("Old notes", SheetKind.OTHER, True),
    ]
    assert preview.suggested == "TB 2025"
    tb = preview.sheets[1]
    assert tb.header_row == 3  # under a title row and a blank row
    assert tb.columns == {"code": 0, "name": 1, "debit": 2, "credit": 3}
    assert tb.width == 4
    assert tb.rows[2].number == 3
    assert tb.rows[2].cells == ("Account Code", "Account Name", "Debit", "Credit")
    assert tb.rows[3].cells == ("101", "Share capital", "", "50,000.00")
    assert preview.sheets[2].rows == () or all(not any(r.cells) for r in preview.sheets[2].rows)


def test_two_candidates_are_never_suggested_between(tmp_path: Path) -> None:
    sheets = {"TB 2025": tb_rows(), "TB 2024": tb_rows(), "Notes": NOTES}
    preview = preview_file(save(workbook(sheets), tmp_path / "tb.xlsx"))
    assert preview.suggested is None
    assert [s.kind for s in preview.sheets] == [SheetKind.TABLE, SheetKind.TABLE, SheetKind.OTHER]


def test_a_sheet_with_some_titles_recognised_makes_the_choice_the_reviewers(tmp_path: Path) -> None:
    half = tb_rows(header=("Code", "Description", "In", "Out"))
    preview = preview_file(save(workbook({"TB": tb_rows(), "Half": half}), tmp_path / "tb.xlsx"))
    assert preview.sheets[1].kind is SheetKind.PARTIAL
    assert preview.sheets[1].columns == {"code": 0, "name": 1}
    assert preview.sheets[1].header_row == 1
    assert preview.suggested is None


def test_the_only_sheet_with_data_is_suggested_even_with_unknown_titles(tmp_path: Path) -> None:
    odd = tb_rows(header=("Ref", "Label", "In", "Out"))
    preview = preview_file(save(workbook({"Data": odd, "Blank": []}), tmp_path / "tb.xlsx"))
    assert preview.suggested == "Data"
    data = preview.sheets[0]
    assert (data.kind, data.header_row, data.columns) == (SheetKind.OTHER, None, {})


def test_several_sheets_and_no_candidate_suggests_nothing(tmp_path: Path) -> None:
    odd = tb_rows(header=("Ref", "Label", "In", "Out"))
    preview = preview_file(save(workbook({"Data": odd, "Notes": NOTES}), tmp_path / "tb.xlsx"))
    assert preview.suggested is None


def test_a_hidden_trial_balance_is_marked_hidden(tmp_path: Path) -> None:
    path = save(workbook({"Cover": NOTES, "TB": tb_rows()}, hidden=("TB",)), tmp_path / "tb.xlsx")
    preview = preview_file(path)
    assert preview.sheets[1].hidden is True
    assert preview.suggested == "TB"  # shown to the reviewer, who sees it is hidden and confirms


def test_one_balance_column_is_recognised_as_a_layout(tmp_path: Path) -> None:
    preview = preview_file(save(workbook({"TB": signed_rows()}), tmp_path / "tb.xlsx"))
    assert preview.sheets[0].kind is SheetKind.TABLE
    assert preview.sheets[0].columns == {"code": 0, "name": 1, "balance": 2}


def test_a_field_named_twice_is_left_for_the_reviewer(tmp_path: Path) -> None:
    doubled = tb_rows(header=("Code", "Name", "Debit", "Credit", "Debit"))
    sheet = preview_file(save(workbook({"TB": doubled}), tmp_path / "tb.xlsx")).sheets[0]
    assert sheet.kind is SheetKind.PARTIAL
    assert sheet.columns == {"code": 0, "name": 1, "credit": 3}


def test_debit_and_credit_win_over_a_balance_column_in_the_guess() -> None:
    guess = guess_header([["Code", "Name", "Debit", "Credit", "Balance", "Currency"]])
    assert guess.complete is True
    assert dict(guess.columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3, "currency": 5}
    assert guess_header([["one title"], ["Code"], []]).row_index is None  # one field is no table


def test_a_sheet_over_the_limit_is_listed_and_never_suggested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long_list: list[list[object]] = [[f"line {n}"] for n in range(40)]
    path = save(workbook({"Ledger": long_list}), tmp_path / "tb.xlsx")
    monkeypatch.setattr(reader, "MAX_ROWS", 20)
    preview = preview_file(path)
    assert preview.sheets[0].kind is SheetKind.TOO_LARGE
    assert preview.sheets[0].rows == ()
    assert preview.suggested is None


def test_the_preview_is_cut_to_a_page_and_its_text_is_cleaned(tmp_path: Path) -> None:
    wide: list[object] = [f"c{n}" for n in range(PREVIEW_COLUMNS + 5)]
    rows: list[list[object]] = [wide, [f"{RLO}evil", "x" * 200, 1.5, True]]
    rows += [[n] for n in range(PREVIEW_ROWS + 10)]
    sheet = preview_file(save(workbook({"S": rows}), tmp_path / "tb.xlsx")).sheets[0]
    assert len(sheet.rows) == PREVIEW_ROWS
    assert sheet.width == PREVIEW_COLUMNS
    assert all(len(row.cells) == PREVIEW_COLUMNS for row in sheet.rows)
    second = sheet.rows[1].cells
    assert second[0] == "evil"  # the direction override is not sent to the screen
    assert len(second[1]) == CELL_TEXT_MAX
    assert second[1].endswith("…")
    assert second[2:4] == ("1.5", "True")


def test_a_sheet_name_with_an_invisible_character_keeps_its_name_and_gets_a_clean_label(
    tmp_path: Path,
) -> None:
    name = f"TB{RLO}2025"
    sheet = preview_file(save(workbook({name: tb_rows()}), tmp_path / "tb.xlsx")).sheets[0]
    assert sheet.name == name  # what the import is asked for
    assert sheet.label == "TB2025"


def test_a_csv_is_one_unnamed_sheet(tmp_path: Path) -> None:
    preview = preview_file(SYNTHETIC / "tb_small_usd.csv")
    assert preview.workbook is False
    assert preview.suggested == ""
    assert len(preview.sheets) == 1
    sheet = preview.sheets[0]
    assert (sheet.name, sheet.kind, sheet.header_row) == ("", SheetKind.TABLE, 3)
    assert sheet.rows[3].cells == ("101", "Share capital", "", "50,000.00")


def test_an_old_xls_workbook_is_previewed() -> None:
    preview = preview_file(SYNTHETIC / "tb_xls_numeric_codes.xls")
    assert preview.workbook is True
    assert [s.kind for s in preview.sheets] == [SheetKind.TABLE]
    assert preview.suggested == preview.sheets[0].name


def test_what_cannot_be_read_at_all_is_an_ingest_error(tmp_path: Path) -> None:
    empty = save(workbook({"A": [], "B": []}), tmp_path / "empty.xlsx")
    with pytest.raises(IngestError, match="workbook contains no data"):
        preview_file(empty)
    not_excel = tmp_path / "tb.xlsx"
    not_excel.write_text("code,name\n", "utf-8")
    with pytest.raises(IngestError, match="not a valid Excel file"):
        preview_file(not_excel)
    no_header = tmp_path / "tb.csv"
    no_header.write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(IngestError, match="no header row found"):
        preview_file(no_header)
    with pytest.raises(IngestError, match="file not found"):
        preview_file(tmp_path / "missing.csv")
