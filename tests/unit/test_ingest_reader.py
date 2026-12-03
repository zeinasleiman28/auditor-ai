"""Unit tests for reading CSV and Excel files safely."""

import io
import zipfile
from pathlib import Path

import openpyxl.xml
import pytest
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference

from auditor_ai.ingest import reader
from auditor_ai.ingest.reader import (
    ReadError,
    check_file,
    decode_csv,
    read_csv,
    read_excel,
)

HEADER = ["Code", "Name", "Debit", "Credit"]


def save(wb: Workbook, path: Path) -> Path:
    wb.save(path)
    return path


def simple_workbook(*rows: list[object]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(HEADER)
    for row in rows:
        ws.append(row)
    return wb


def patch_sheet_xml(path: Path, old: bytes, new: bytes) -> None:
    """Rewrite xl/worksheets/sheet1.xml inside a saved workbook."""
    src = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                assert old in data
                data = data.replace(old, new, 1)
            dst.writestr(item, data)
    path.write_bytes(out.getvalue())


# --- check_file ---------------------------------------------------------------


def test_supported_suffixes_are_accepted(tmp_path: Path) -> None:
    for name in ("tb.csv", "tb.XLS", "tb.XLSX", "tb.xlsm"):
        (tmp_path / name).write_bytes(b"x")
        assert check_file(tmp_path / name) == Path(name).suffix.lower()


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ReadError, match=r"file not found: absent.csv"):
        check_file(tmp_path / "absent.csv")


def test_corrupt_legacy_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "tb.xls").write_bytes(b"x")
    with pytest.raises(ReadError, match="could not read legacy workbook"):
        read_excel(tmp_path / "tb.xls")


@pytest.mark.parametrize("name", ["tb.pdf", "tb"])
def test_unsupported_types_are_refused(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_bytes(b"x")
    with pytest.raises(ReadError, match="unsupported file type"):
        check_file(tmp_path / name)


def test_oversized_file_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_FILE_BYTES", 10)
    (tmp_path / "tb.csv").write_bytes(b"x" * 11)
    with pytest.raises(ReadError, match="file is 11 bytes; the limit is 10 bytes"):
        check_file(tmp_path / "tb.csv")


# --- CSV ----------------------------------------------------------------------


def test_utf8_with_byte_order_mark_is_decoded(tmp_path: Path) -> None:
    path = tmp_path / "tb.csv"
    path.write_bytes(b"\xef\xbb\xbfCode,Name\n")
    assert decode_csv(path, "utf-8") == "Code,Name\n"


def test_cp1256_is_decoded_only_when_asked(tmp_path: Path) -> None:
    path = tmp_path / "tb.csv"
    path.write_bytes("رقم الحساب".encode("cp1256"))
    assert decode_csv(path, "cp1256") == "رقم الحساب"
    with pytest.raises(ReadError, match="encoding='cp1256'"):
        decode_csv(path, "utf-8")


def test_unsupported_encoding_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "tb.csv"
    path.write_bytes(b"x")
    with pytest.raises(ReadError, match="unsupported encoding 'latin-1'"):
        decode_csv(path, "latin-1")


def test_csv_rows_are_numbered_from_one() -> None:
    sheet = read_csv("Code;Name\n512;Bank\n", ";")
    assert [(r.number, r.cells) for r in sheet.rows] == [
        (1, ("Code", "Name")),
        (2, ("512", "Bank")),
    ]


def test_malformed_csv_is_an_error() -> None:
    with pytest.raises(ReadError, match="malformed CSV"):
        read_csv('Code,Name\n512,"Bank\n', ",")


def test_csv_row_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_ROWS", 2)
    with pytest.raises(ReadError, match="file has 3 rows; the limit is 2"):
        read_csv("a\nb\nc\n", ",")


def test_csv_column_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_COLUMNS", 3)
    with pytest.raises(ReadError, match="row 2 has 4 columns; the limit is 3"):
        read_csv("a,b,c\na,b,c,d\n", ",")


# --- Excel: values, formulas, hidden rows and columns -------------------------


def test_defusedxml_is_active() -> None:
    assert openpyxl.xml.DEFUSEDXML


def test_excel_parsing_fails_closed_without_defusedxml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = save(simple_workbook(["512", "Bank", 1, None]), tmp_path / "tb.xlsx")
    monkeypatch.setattr(openpyxl.xml, "DEFUSEDXML", False)
    with pytest.raises(ReadError, match="defusedxml is not active"):
        read_excel(path)


def test_xml_entity_declaration_is_refused(tmp_path: Path) -> None:
    path = save(simple_workbook(["512", "Bank", 1, None]), tmp_path / "tb.xlsx")
    patch_sheet_xml(path, b"<worksheet", b'<!DOCTYPE w [<!ENTITY lol "lol">]><worksheet')
    with pytest.raises(ReadError, match="could not read workbook") as exc_info:
        read_excel(path)
    chain = []
    exc: BaseException | None = exc_info.value
    while exc is not None:
        chain.append(type(exc).__name__)
        exc = exc.__cause__ or exc.__context__
    assert "EntitiesForbidden" in chain


def test_values_are_read_with_row_numbers(tmp_path: Path) -> None:
    path = save(simple_workbook([512, "Bank", 100.5, None]), tmp_path / "tb.xlsx")
    rows = read_excel(path).rows
    assert rows[1].number == 2
    assert rows[1].cells == (512, "Bank", 100.5, None)


def test_formula_without_cached_value_is_reported(tmp_path: Path) -> None:
    wb = simple_workbook(["512", "Bank", "=SUM(1,2)", None])
    path = save(wb, tmp_path / "tb.xlsx")
    row = read_excel(path).rows[1]
    assert row.cells[2] is None
    assert row.uncached_formula_columns == (2,)
    assert row.cached_formula_columns == ()


def test_formula_with_cached_value_is_reported(tmp_path: Path) -> None:
    path = save(simple_workbook(["512", "Bank", "=SUM(1,2)", None]), tmp_path / "tb.xlsx")
    patch_sheet_xml(path, b"<f>SUM(1,2)</f><v />", b"<f>SUM(1,2)</f><v>3</v>")
    row = read_excel(path).rows[1]
    assert row.cells[2] == 3
    assert row.cached_formula_columns == (2,)
    assert row.uncached_formula_columns == ()


def test_hidden_rows_are_reported(tmp_path: Path) -> None:
    wb = simple_workbook(["512", "Bank", 1, None], ["101", "Capital", None, 1])
    ws = wb.active
    assert ws is not None
    ws.row_dimensions[3].hidden = True
    rows = read_excel(save(wb, tmp_path / "tb.xlsx")).rows
    assert [r.hidden for r in rows] == [False, False, True]


def test_hidden_columns_with_data_are_reported(tmp_path: Path) -> None:
    wb = simple_workbook(["512", "Bank", 1, None, "secret"])
    ws = wb.active
    assert ws is not None
    ws.column_dimensions["E"].hidden = True  # holds data
    ws.column_dimensions["G"].hidden = True  # empty: not worth a note
    ws.column_dimensions["A"].width = 20  # has dimensions but is visible
    assert read_excel(save(wb, tmp_path / "tb.xlsx")).hidden_columns == (4,)


# --- Excel: sheets (I7) -------------------------------------------------------


def two_sheet_workbook() -> Workbook:
    wb = simple_workbook(["512", "Bank", 1, None])
    wb.active.title = "TB 2025"  # type: ignore[union-attr]
    other = wb.create_sheet("Notes")
    other.append(["free text"])
    return wb


def test_several_sheets_with_data_need_a_name(tmp_path: Path) -> None:
    path = save(two_sheet_workbook(), tmp_path / "tb.xlsx")
    with pytest.raises(ReadError, match=r"2 sheets with data \(TB 2025, Notes\); name the sheet"):
        read_excel(path)


def test_named_sheet_is_read(tmp_path: Path) -> None:
    path = save(two_sheet_workbook(), tmp_path / "tb.xlsx")
    assert read_excel(path, sheet="Notes").rows[0].cells == ("free text",)


def test_unknown_sheet_name_lists_the_sheets(tmp_path: Path) -> None:
    path = save(two_sheet_workbook(), tmp_path / "tb.xlsx")
    with pytest.raises(ReadError, match="sheet 'TB' not found; sheets: TB 2025, Notes"):
        read_excel(path, sheet="TB")


def test_empty_extra_sheets_and_chart_sheets_are_ignored(tmp_path: Path) -> None:
    wb = simple_workbook(["512", "Bank", 1, None])
    wb.create_sheet("Empty")
    chart = BarChart()
    chart.add_data(Reference(wb.active, min_col=3, min_row=1, max_row=2), titles_from_data=True)
    wb.create_chartsheet("Chart").add_chart(chart)
    assert len(read_excel(save(wb, tmp_path / "tb.xlsx")).rows) == 2


def test_parser_failures_of_any_type_become_read_errors(tmp_path: Path) -> None:
    wb = simple_workbook(["512", "Bank", 1, None])
    wb.create_chartsheet("Chart")  # a chart sheet without a chart: openpyxl cannot read it back
    with pytest.raises(ReadError, match=r"could not read workbook \(\w+\)"):
        read_excel(save(wb, tmp_path / "tb.xlsx"))


def test_empty_workbook_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ReadError, match="workbook contains no data"):
        read_excel(save(Workbook(), tmp_path / "tb.xlsx"))


# --- Excel: caps and corrupt files ---------------------------------------------


def test_sheet_row_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = save(simple_workbook(["1", "a", 1, None], ["2", "b", None, 1]), tmp_path / "tb.xlsx")
    monkeypatch.setattr(reader, "MAX_ROWS", 2)
    with pytest.raises(ReadError, match="sheet has 3 rows; the limit is 2"):
        read_excel(path)


def test_sheet_column_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = save(simple_workbook(), tmp_path / "tb.xlsx")
    monkeypatch.setattr(reader, "MAX_COLUMNS", 3)
    with pytest.raises(ReadError, match="sheet has 4 columns; the limit is 3"):
        read_excel(path)


def test_zip_bomb_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = save(simple_workbook(), tmp_path / "tb.xlsx")
    monkeypatch.setattr(reader, "MAX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(ReadError, match=r"workbook expands to \d+ bytes; the limit is 100"):
        read_excel(path)


def test_not_a_zip_file_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "tb.xlsx"
    path.write_text("Code,Name,Debit,Credit\n", encoding="utf-8")
    with pytest.raises(ReadError, match="not a valid Excel file"):
        read_excel(path)


def test_zip_without_workbook_parts_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "tb.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("hello.txt", "not a workbook")
    with pytest.raises(ReadError, match="could not read workbook"):
        read_excel(path)


def test_modern_excel_error_in_account_code_is_rejected(tmp_path: Path) -> None:
    path = save(simple_workbook(["#REF!", "Bank", 0, 0]), tmp_path / "error.xlsx")
    with pytest.raises(ReadError, match="row 2, column 1: Excel cell error"):
        read_excel(path)


def test_macro_enabled_workbook_type_reads_the_same_cells(tmp_path: Path) -> None:
    original = save(simple_workbook(["512", "Bank", 10, None]), tmp_path / "tb.xlsx")
    target = tmp_path / "tb.xlsm"
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(target, "w") as dest:
        for name in source.namelist():
            data = source.read(name)
            if name == "[Content_Types].xml":
                data = data.replace(
                    b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                    b"application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                )
            dest.writestr(name, data)
    assert read_excel(target) == read_excel(original)
