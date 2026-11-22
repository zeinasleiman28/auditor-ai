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
* A workbook with more than one sheet holding data must name the sheet.
* Old .xls workbooks (Excel 97-2003) are read with xlrd, from memory, after
  checking the file really is one (many "xls" exports are web pages or text).
  xlrd never runs macros and never evaluates formulas. It cannot say which
  cells hold a formula, so the loader records one note for the whole file.
"""

import csv
import io
import zipfile
from collections.abc import Callable, Mapping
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


def _has_data(ws: Worksheet) -> bool:
    return any(v is not None for row in ws.iter_rows(values_only=True) for v in row)


def _pick_sheet[S](
    names: list[str],
    worksheets: Mapping[str, S],
    sheet: str | None,
    has_data: Callable[[S], bool],
) -> str:
    if sheet is not None:
        if sheet not in worksheets:
            raise ReadError(f"sheet {sheet!r} not found; sheets: {', '.join(names)}")
        return sheet
    with_data = [name for name in names if name in worksheets and has_data(worksheets[name])]
    if not with_data:
        raise ReadError("workbook contains no data")
    if len(with_data) > 1:
        raise ReadError(
            f"workbook has {len(with_data)} sheets with data ({', '.join(with_data)}); "
            "name the sheet to read"
        )
    return with_data[0]


def _hidden_columns(ws: Worksheet) -> set[int]:
    hidden: set[int] = set()
    for dim in ws.column_dimensions.values():
        if dim.hidden and dim.min is not None and dim.max is not None:
            hidden.update(range(dim.min - 1, dim.max))
    return hidden


def _sheet_rows(values: Worksheet, formulas: Worksheet) -> RawSheet:
    if values.max_row > MAX_ROWS:
        raise ReadError(f"sheet has {values.max_row} rows; the limit is {MAX_ROWS}")
    if values.max_column > MAX_COLUMNS:
        raise ReadError(f"sheet has {values.max_column} columns; the limit is {MAX_COLUMNS}")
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
    return RawSheet(rows=tuple(rows), hidden_columns=tuple(hidden))


def read_excel(path: Path, sheet: str | None = None) -> RawSheet:
    """Read one sheet of an .xlsx/.xlsm workbook, with formulas reported, never evaluated."""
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
        worksheets = _worksheets(values_wb)
        name = _pick_sheet(values_wb.sheetnames, worksheets, sheet, _has_data)
        return _sheet_rows(worksheets[name], _worksheets(formulas_wb)[name])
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


def _xls_has_data(ws: xlrd.sheet.Sheet) -> bool:
    return any(c.ctype not in _XLS_EMPTY and c.value != "" for row in ws.get_rows() for c in row)


def _xls_rows(ws: xlrd.sheet.Sheet, datemode: int) -> RawSheet:
    if ws.nrows > MAX_ROWS:
        raise ReadError(f"sheet has {ws.nrows} rows; the limit is {MAX_ROWS}")
    if ws.ncols > MAX_COLUMNS:
        raise ReadError(f"sheet has {ws.ncols} columns; the limit is {MAX_COLUMNS}")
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
    return RawSheet(rows=tuple(rows), hidden_columns=tuple(hidden_columns), formulas_reported=False)


def read_xls(path: Path, sheet: str | None = None) -> RawSheet:
    """Read one sheet of an Excel 97-2003 workbook. Cached values only; nothing is run."""
    data = path.read_bytes()  # at most MAX_FILE_BYTES; .xls is not compressed, so no bomb guard
    _check_xls_bytes(data)
    try:
        # formatting_info=True is what makes xlrd keep hidden rows and columns.
        # logfile: xlrd prints warnings that can quote cell text; they are discarded.
        book = xlrd.open_workbook(file_contents=data, formatting_info=True, logfile=io.StringIO())
        worksheets = {ws.name: ws for ws in book.sheets()}
        name = _pick_sheet(book.sheet_names(), worksheets, sheet, _xls_has_data)
        return _xls_rows(worksheets[name], book.datemode)
    except ReadError:
        raise
    except Exception as exc:
        # Untrusted file, third-party parser: any failure means "not readable".
        if "encrypt" in str(exc).lower():
            raise ReadError(
                "the workbook is password-protected; remove the password in Excel and save as .xlsx"
            ) from exc
        raise ReadError(f"could not read workbook ({type(exc).__name__})") from exc
