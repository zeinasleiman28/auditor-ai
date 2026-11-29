"""Unit tests for reading CSV and Excel files safely."""

import io
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import openpyxl.xml
import pytest
import xlrd
import xlrd.sheet
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference

from auditor_ai.ingest import reader
from auditor_ai.ingest.reader import (
    ReadError,
    check_file,
    decode_csv,
    read_csv,
    read_excel,
    read_xls,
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
    for name in ("tb.csv", "tb.XLSX", "tb.xlsm"):
        (tmp_path / name).write_bytes(b"x")
        assert check_file(tmp_path / name) == Path(name).suffix.lower()


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ReadError, match=r"file not found: absent.csv"):
        check_file(tmp_path / "absent.csv")


def test_old_xls_passes_the_file_check(tmp_path: Path) -> None:
    (tmp_path / "tb.XLS").write_bytes(b"x")
    assert check_file(tmp_path / "tb.XLS") == ".xls"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"PK\x03\x04rest", r"is an \.xlsx workbook; rename it to \.xlsx"),
        (b"\xef\xbb\xbf  <html><body>", r"web page or XML export.*save as \.xlsx"),
        (b"Code,Name,Debit,Credit", r"not an Excel 97-2003 workbook.*save as \.xlsx"),
        (b"", r"not an Excel 97-2003 workbook"),
    ],
)
def test_a_file_only_named_xls_is_refused_with_what_it_really_is(
    tmp_path: Path, content: bytes, message: str
) -> None:
    (tmp_path / "tb.xls").write_bytes(content)
    with pytest.raises(ReadError, match=message):
        read_xls(tmp_path / "tb.xls")


def test_a_broken_old_workbook_is_refused_by_exception_type_only(tmp_path: Path) -> None:
    """The real header, then garbage: the parser fails and no file text reaches the message."""
    (tmp_path / "tb.xls").write_bytes(reader.OLE_MAGIC + b"Secret Account Name" * 40)
    with pytest.raises(ReadError, match=r"^could not read workbook \(\w+\)$"):
        read_xls(tmp_path / "tb.xls")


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


# --- Old Excel (.xls) ---------------------------------------------------------------------

OLD_XLS = Path(__file__).parents[2] / "data" / "synthetic" / "tb_xls_numeric_codes.xls"


def test_a_real_old_workbook_is_read_with_whole_numbers_as_xlsx_gives_them() -> None:
    sheet = read_xls(OLD_XLS)
    assert sheet.formulas_reported is False
    assert sheet.hidden_columns == ()
    codes = [row.cells[0] for row in sheet.rows if isinstance(row.cells[0], int)]
    assert codes == [101, 213, 411, 512, 601, 701]
    assert any(18000.3 < c < 18000.31 for row in sheet.rows for c in row.cells if type(c) is float)


def test_a_named_sheet_of_an_old_workbook_must_exist() -> None:
    with pytest.raises(ReadError, match=r"sheet 'nope' not found"):
        read_xls(OLD_XLS, sheet="nope")


@pytest.mark.parametrize(
    ("ctype", "value", "expected"),
    [
        (xlrd.XL_CELL_EMPTY, "", None),
        (xlrd.XL_CELL_BLANK, "", None),
        (xlrd.XL_CELL_TEXT, "", None),
        (xlrd.XL_CELL_TEXT, "Bank", "Bank"),
        (xlrd.XL_CELL_NUMBER, 4011.0, 4011),
        (xlrd.XL_CELL_NUMBER, 12.5, 12.5),
        (xlrd.XL_CELL_DATE, 45657.0, datetime(2024, 12, 31)),  # noqa: DTZ001 (Excel has no zone)
        (xlrd.XL_CELL_BOOLEAN, 1, True),
        (xlrd.XL_CELL_ERROR, 7, "#DIV/0!"),
        (xlrd.XL_CELL_ERROR, 99, "#ERROR"),
    ],
)
def test_each_old_cell_kind_becomes_what_openpyxl_gives(
    ctype: int, value: object, expected: object
) -> None:
    got = reader._xls_value(xlrd.sheet.Cell(ctype, value), 0)
    assert got == expected
    assert type(got) is type(expected)


class FakeXlsSheet:
    """The parts of an xlrd sheet the reader uses."""

    def __init__(
        self,
        rows: list[list[object]],
        hidden_rows: tuple[int, ...] = (),
        hidden_cols: tuple[int, ...] = (),
        visibility: int = 0,
    ) -> None:
        self._rows = rows
        self.name = "Old"
        self.visibility = visibility
        self.nrows = len(rows)
        self.ncols = max((len(r) for r in rows), default=0)
        self.rowinfo_map = {i: SimpleNamespace(hidden=True) for i in hidden_rows}
        self.colinfo_map = {i: SimpleNamespace(hidden=True) for i in hidden_cols}

    def row(self, index: int) -> list[xlrd.sheet.Cell]:
        return [
            xlrd.sheet.Cell(xlrd.XL_CELL_EMPTY if v is None else xlrd.XL_CELL_TEXT, v or "")
            for v in self._rows[index]
        ]


def test_hidden_rows_and_hidden_columns_with_data_are_reported() -> None:
    sheet = FakeXlsSheet(
        [["Code", "Name", None, "x"], ["512", "Bank", None, "y"]],
        hidden_rows=(1,),
        hidden_cols=(2, 3),  # column 2 is empty: nothing hidden there
    )
    raw = reader._xls_rows(sheet, 0)  # type: ignore[arg-type]
    assert [r.hidden for r in raw.rows] == [False, True]
    assert [r.number for r in raw.rows] == [1, 2]
    assert raw.hidden_columns == (3,)


def test_an_old_sheet_over_the_limits_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """It is not read (no rows), it says why, and choosing it is the error."""
    monkeypatch.setattr(reader, "MAX_ROWS", 1)
    tall = reader._xls_rows(FakeXlsSheet([["a"], ["b"]]), 0)  # type: ignore[arg-type]
    assert tall.rows == ()
    with pytest.raises(ReadError, match="sheet has 2 rows; the limit is 1"):
        reader.pick_sheet([tall], None)
    monkeypatch.setattr(reader, "MAX_ROWS", 100)
    monkeypatch.setattr(reader, "MAX_COLUMNS", 1)
    wide = reader._xls_rows(FakeXlsSheet([["a", "b"]]), 0)  # type: ignore[arg-type]
    with pytest.raises(ReadError, match="sheet has 2 columns; the limit is 1"):
        reader.pick_sheet([wide], "Old")


def test_a_password_protected_old_workbook_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    def encrypted(**kwargs: object) -> None:
        raise xlrd.XLRDError("Workbook is encrypted")

    monkeypatch.setattr(reader.xlrd, "open_workbook", encrypted)
    with pytest.raises(ReadError, match="password-protected; remove the password"):
        read_xls(OLD_XLS)
