"""Read CSV and Excel files into raw rows, safely. No interpretation happens here.

Client files are untrusted input:

* Size caps: 10 MB on disk, 20,000 rows, 100 columns. For .xlsx/.xlsm, the
  total uncompressed size is checked before parsing (zip-bomb guard).
* Excel XML is parsed only while defusedxml is active (openpyxl uses it when
  installed); otherwise reading fails closed. Macros are never loaded or run.
* Formulas are never evaluated. Each formula cell is reported with its
  column, and whether Excel saved a cached result for it. The loader turns a
  missing cached value into a row error, never a silent 0.
* Hidden rows and hidden columns that contain data are reported, so the
  loader can show them to the reviewer.
* Every worksheet is read and returned (``read_excel_sheets``, ``read_xls_sheets``),
  with its name and whether it is hidden; which one holds the trial balance is the
  loader's decision. ``read_excel`` and ``read_xls`` return one sheet: the named one, or
  the only one holding data; they never choose between two.
* A worksheet over the row or column limit is not read; it says why, and choosing it
  is an error.
* Old .xls workbooks (Excel 97-2003) are read with xlrd, from memory, after
  checking the file really is one (many "xls" exports are web pages or text).
  xlrd never runs macros and never evaluates formulas. It cannot say which
  cells hold a formula, so the loader records one note for the whole file.
"""

import csv
import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import openpyxl.xml
import xlrd
import xlrd.sheet
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ROWS = 20_000
MAX_COLUMNS = 100

CSV_DELIMITERS = (",", ";", "\t")
CSV_ENCODINGS = {"utf-8": "utf-8-sig", "cp1256": "cp1256"}
"""Accepted encodings (Excel's UTF-8 byte-order mark is tolerated). Never guessed."""

EXCEL_SUFFIXES = (".xlsx", ".xlsm")
XLS_SUFFIX = ".xls"
OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
"""The first eight bytes of every real Excel 97-2003 workbook (an OLE2 compound file)."""


class ReadError(ValueError):
    """The file cannot be read safely; the message says why."""


@dataclass(frozen=True)
class RawRow:
    """One spreadsheet row as stored, before any interpretation."""

    number: int
    """1-based row number, as the user sees it in Excel."""
    cells: tuple[object, ...]
    hidden: bool = False
    cached_formula_columns: tuple[int, ...] = ()
    """0-based columns holding a formula whose cached result is used."""
    uncached_formula_columns: tuple[int, ...] = ()
    """0-based columns holding a formula with no cached result."""


@dataclass(frozen=True)
class RawSheet:
    """All rows of one sheet, plus the hidden columns that contain data."""

    rows: tuple[RawRow, ...]
    hidden_columns: tuple[int, ...] = ()
    formulas_reported: bool = True
    """False for .xls: the reader cannot tell a formula's result from a typed value."""
    name: str = ""
    """The worksheet's name; empty for a CSV file."""
    hidden: bool = False
    """The worksheet itself is hidden in the workbook."""
    too_large: str | None = None
    """Why the worksheet was not read (over the row or column limit); it then has no rows."""

    @property
    def has_data(self) -> bool:
        return any(cell is not None for row in self.rows for cell in row.cells)


def check_file(path: Path) -> str:
    """Check the file exists, is small enough and has a supported type; return its suffix."""
    if not path.is_file():
        raise ReadError(f"file not found: {path.name}")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ReadError(f"file is {size} bytes; the limit is {MAX_FILE_BYTES} bytes (10 MB)")
    suffix = path.suffix.lower()
    if suffix not in (".csv", XLS_SUFFIX, *EXCEL_SUFFIXES):
        raise ReadError(
            f"unsupported file type {suffix or '(none)'}: use .csv, .xlsx, .xlsm or .xls"
        )
    return suffix


# --- CSV ----------------------------------------------------------------------


def decode_csv(path: Path, encoding: str) -> str:
    """Decode the whole file with an explicitly chosen encoding."""
    if encoding not in CSV_ENCODINGS:
        raise ReadError(
            f"unsupported encoding {encoding!r}: use one of {', '.join(sorted(CSV_ENCODINGS))}"
        )
    try:
        return path.read_bytes().decode(CSV_ENCODINGS[encoding])
    except UnicodeDecodeError as exc:
        # Only UTF-8 can fail here: cp1256 maps every byte, which is exactly why
        # it is never guessed (wrong text would decode without any error).
        raise ReadError(
            f"file is not valid {encoding} at byte {exc.start} "
            "(an Arabic Windows export may need encoding='cp1256')"
        ) from exc


def read_csv(text: str, delimiter: str) -> RawSheet:
    """Split decoded CSV text into rows with the given delimiter."""
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error as exc:
        raise ReadError(f"malformed CSV: {exc}") from exc
    if len(rows) > MAX_ROWS:
        raise ReadError(f"file has {len(rows)} rows; the limit is {MAX_ROWS}")
    for number, row in enumerate(rows, start=1):
        if len(row) > MAX_COLUMNS:
            raise ReadError(f"row {number} has {len(row)} columns; the limit is {MAX_COLUMNS}")
    return RawSheet(rows=tuple(RawRow(number=n, cells=tuple(r)) for n, r in enumerate(rows, 1)))


# --- Excel --------------------------------------------------------------------


def _worksheets(workbook: Workbook) -> dict[str, Worksheet]:
    """The workbook's worksheets by name (chart sheets have no cells and are skipped)."""
    result: dict[str, Worksheet] = {}
    for name in workbook.sheetnames:
        ws = workbook[name]
        if isinstance(ws, Worksheet):
            result[name] = ws
    return result


def _check_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise ReadError("not a valid Excel file (.xlsx/.xlsm are zip archives)") from exc
    if total > MAX_UNCOMPRESSED_BYTES:
        raise ReadError(
            f"workbook expands to {total} bytes; the limit is {MAX_UNCOMPRESSED_BYTES} bytes"
        )


def sheets_with_data(sheets: Sequence[RawSheet]) -> list[RawSheet]:
    """The worksheets that hold something (one too large to read counts: it is not empty)."""
    return [sheet for sheet in sheets if sheet.has_data or sheet.too_large is not None]


def pick_sheet(sheets: Sequence[RawSheet], name: str | None) -> RawSheet:
    """The named worksheet, or the only one holding data. Never a choice between two."""
    if name is not None:
        found = next((sheet for sheet in sheets if sheet.name == name), None)
        if found is None:
            names = ", ".join(sheet.name for sheet in sheets)
            raise ReadError(f"sheet {name!r} not found; sheets: {names}")
    else:
        with_data = sheets_with_data(sheets)
        if not with_data:
            raise ReadError("workbook contains no data")
        if len(with_data) > 1:
            names = ", ".join(sheet.name for sheet in with_data)
            raise ReadError(
                f"workbook has {len(with_data)} sheets with data ({names}); name the sheet to read"
            )
        found = with_data[0]
    if found.too_large is not None:
        raise ReadError(found.too_large)
    return found


def _hidden_columns(ws: Worksheet) -> set[int]:
    hidden: set[int] = set()
    for dim in ws.column_dimensions.values():
        if dim.hidden and dim.min is not None and dim.max is not None:
            hidden.update(range(dim.min - 1, dim.max))
    return hidden


def _too_large(rows: int, columns: int) -> str | None:
    if rows > MAX_ROWS:
        return f"sheet has {rows} rows; the limit is {MAX_ROWS}"
    if columns > MAX_COLUMNS:
        return f"sheet has {columns} columns; the limit is {MAX_COLUMNS}"
    return None


def _sheet_rows(values: Worksheet, formulas: Worksheet, name: str) -> RawSheet:
    sheet_hidden = values.sheet_state != "visible"
    too_large = _too_large(values.max_row, values.max_column)
    if too_large is not None:
        return RawSheet(rows=(), name=name, hidden=sheet_hidden, too_large=too_large)
    rows = []
    used_columns: set[int] = set()
    value_rows = values.iter_rows(values_only=True)
    formula_rows = formulas.iter_rows()
    for number, (cells, formula_cells) in enumerate(zip(value_rows, formula_rows, strict=True), 1):
        cached: list[int] = []
        uncached: list[int] = []
        for col, (value, cell) in enumerate(zip(cells, formula_cells, strict=True)):
            if value is not None:
                used_columns.add(col)
            if cell.data_type == "f":
                (cached if value is not None else uncached).append(col)
        dim = values.row_dimensions.get(number)
        rows.append(
            RawRow(
                number=number,
                cells=tuple(cells),
                hidden=bool(dim is not None and dim.hidden),
                cached_formula_columns=tuple(cached),
                uncached_formula_columns=tuple(uncached),
            )
        )
    hidden = sorted(_hidden_columns(values) & used_columns)
    return RawSheet(rows=tuple(rows), hidden_columns=tuple(hidden), name=name, hidden=sheet_hidden)


def read_excel(path: Path, sheet: str | None = None) -> RawSheet:
    """Read one sheet of an .xlsx/.xlsm workbook: the named one, or the only one with data."""
    return pick_sheet(read_excel_sheets(path), sheet)


def read_excel_sheets(path: Path) -> tuple[RawSheet, ...]:
    """Every worksheet of an .xlsx/.xlsm workbook, in the workbook's order, with formulas
    reported, never evaluated."""
    if not openpyxl.xml.DEFUSEDXML:
        raise ReadError("refusing to parse Excel XML: defusedxml is not active")
    _check_zip(path)
    data = path.read_bytes()  # at most MAX_FILE_BYTES; parsing from memory leaks no handles
    try:
        # Two loads of the same file: one sees cached results, the other formulas.
        values_wb = load_workbook(io.BytesIO(data), data_only=True)
        formulas_wb = load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:
        # Untrusted file, third-party parser: openpyxl raises many exception types
        # on malformed input (including defusedxml's refusals, as ValueError).
        # Every one of them means "not readable", never a partial result.
        raise ReadError(f"could not read workbook ({type(exc).__name__})") from exc
    try:
        formulas = _worksheets(formulas_wb)
        return tuple(
            _sheet_rows(ws, formulas[name], name) for name, ws in _worksheets(values_wb).items()
        )
    finally:
        values_wb.close()
        formulas_wb.close()


# --- Old Excel (.xls) -----------------------------------------------------------

_XLS_EMPTY = (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
_SAVE_AS = "open it in Excel and save as .xlsx"


def _check_xls_bytes(data: bytes) -> None:
    """Refuse a file that is only named .xls; say what it really is when that is clear."""
    if data.startswith(OLE_MAGIC):
        return
    if data.startswith(b"PK"):
        raise ReadError("the file is named .xls but is an .xlsx workbook; rename it to .xlsx")
    if data[:512].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        raise ReadError(
            f"the file is named .xls but is a web page or XML export, not a workbook; {_SAVE_AS}"
        )
    raise ReadError(f"the file is named .xls but is not an Excel 97-2003 workbook; {_SAVE_AS}")


def _xls_value(cell: xlrd.sheet.Cell, datemode: int) -> object:
    """One cell as openpyxl would give it for the same workbook saved as .xlsx."""
    kind, value = cell.ctype, cell.value
    if kind in _XLS_EMPTY or value == "":
        return None
    if kind == xlrd.XL_CELL_NUMBER:
        # .xls stores every number as a float; .xlsx gives 4011 for the same cell.
        return int(value) if float(value).is_integer() else value
    if kind == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(float(value), 1 if datemode else 0)
    if kind == xlrd.XL_CELL_BOOLEAN:
        return bool(value)
    if kind == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(int(value), "#ERROR")
    return value


def _xls_rows(ws: xlrd.sheet.Sheet, datemode: int) -> RawSheet:
    sheet_hidden = ws.visibility != 0
    too_large = _too_large(ws.nrows, ws.ncols)
    if too_large is not None:
        return RawSheet(
            rows=(), formulas_reported=False, name=ws.name, hidden=sheet_hidden, too_large=too_large
        )
    rows = []
    used_columns: set[int] = set()
    for index in range(ws.nrows):
        cells = tuple(_xls_value(cell, datemode) for cell in ws.row(index))
        used_columns.update(col for col, value in enumerate(cells) if value is not None)
        info = ws.rowinfo_map.get(index)
        hidden = bool(info is not None and info.hidden)
        rows.append(RawRow(number=index + 1, cells=cells, hidden=hidden))
    hidden_columns = sorted(
        col for col, info in ws.colinfo_map.items() if info.hidden and col in used_columns
    )
    return RawSheet(
        rows=tuple(rows),
        hidden_columns=tuple(hidden_columns),
        formulas_reported=False,
        name=ws.name,
        hidden=sheet_hidden,
    )


def read_xls(path: Path, sheet: str | None = None) -> RawSheet:
    """Read one sheet of an Excel 97-2003 workbook: the named one, or the only one with data."""
    return pick_sheet(read_xls_sheets(path), sheet)


def read_xls_sheets(path: Path) -> tuple[RawSheet, ...]:
    """Every worksheet of an Excel 97-2003 workbook. Cached values only; nothing is run."""
    data = path.read_bytes()  # at most MAX_FILE_BYTES; .xls is not compressed, so no bomb guard
    _check_xls_bytes(data)
    try:
        # formatting_info=True is what makes xlrd keep hidden rows and columns.
        # logfile: xlrd prints warnings that can quote cell text; they are discarded.
        book = xlrd.open_workbook(file_contents=data, formatting_info=True, logfile=io.StringIO())
        return tuple(_xls_rows(ws, book.datemode) for ws in book.sheets())
    except Exception as exc:
        # Untrusted file, third-party parser: any failure means "not readable".
        if "encrypt" in str(exc).lower():
            raise ReadError(
                "the workbook is password-protected; remove the password in Excel and save as .xlsx"
            ) from exc
        raise ReadError(f"could not read workbook ({type(exc).__name__})") from exc
