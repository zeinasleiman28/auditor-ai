"""Read CSV and Excel files into raw rows, safely. No interpretation happens here.

Client files are untrusted input:

* Size caps: 10 MB on disk, 20,000 rows, 100 columns. For .xlsx/.xlsm, the
  total uncompressed size is checked before parsing (zip-bomb guard).
* Excel XML is parsed only while defusedxml is active (openpyxl uses it when
  installed); otherwise reading fails closed. Macros are never loaded or run.
* Formulas are never evaluated. In modern workbooks each formula is reported with its
  column, and whether Excel saved a cached result for it. The loader turns a
  missing cached value into a row error, never a silent 0.
* Hidden rows and hidden columns that contain data are reported, so the
  loader can show them to the reviewer.
* A workbook with more than one sheet holding data must name the sheet.
"""

import csv
import io
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import openpyxl.xml
import xlrd  # type: ignore[import-untyped]
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ROWS = 20_000
MAX_COLUMNS = 100

CSV_DELIMITERS = (",", ";", "\t")
CSV_ENCODINGS = {"utf-8": "utf-8-sig", "cp1256": "cp1256"}
"""Accepted encodings (Excel's UTF-8 byte-order mark is tolerated). Never guessed."""

EXCEL_SUFFIXES = (".xls", ".xlsx", ".xlsm")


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


def check_file(path: Path) -> str:
    """Check the file exists, is small enough and has a supported type; return its suffix."""
    if not path.is_file():
        raise ReadError(f"file not found: {path.name}")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ReadError(f"file is {size} bytes; the limit is {MAX_FILE_BYTES} bytes (10 MB)")
    suffix = path.suffix.lower()
    if suffix not in (".csv", *EXCEL_SUFFIXES):
        raise ReadError(
            f"unsupported file type {suffix or '(none)'}: use .csv, .xls, .xlsx or .xlsm"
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


def _check_dimensions(rows: int, columns: int) -> None:
    if rows > MAX_ROWS:
        raise ReadError(f"sheet has {rows} rows; the limit is {MAX_ROWS}")
    if columns > MAX_COLUMNS:
        raise ReadError(f"sheet has {columns} columns; the limit is {MAX_COLUMNS}")


def _has_data(ws: Worksheet) -> bool:
    _check_dimensions(ws.max_row, ws.max_column)
    return any(v is not None for row in ws.iter_rows(values_only=True) for v in row)


def _pick_sheet(names: list[str], populated: Iterable[str], sheet: str | None) -> str:
    if sheet is not None:
        if sheet not in names:
            raise ReadError(f"sheet {sheet!r} not found; sheets: {', '.join(names)}")
        return sheet
    with_data = list(populated)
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
    _check_dimensions(values.max_row, values.max_column)
    rows = []
    used_columns: set[int] = set()
    value_rows = values.iter_rows()
    formula_rows = formulas.iter_rows()
    for number, (cells, formula_cells) in enumerate(zip(value_rows, formula_rows, strict=True), 1):
        cached: list[int] = []
        uncached: list[int] = []
        for col, (saved, cell) in enumerate(zip(cells, formula_cells, strict=True)):
            if saved.data_type == "e":
                raise ReadError(f"row {number}, column {col + 1}: Excel cell error")
            value = saved.value
            if value is not None:
                used_columns.add(col)
            if cell.data_type == "f":
                (cached if value is not None else uncached).append(col)
        dim = values.row_dimensions.get(number)
        rows.append(
            RawRow(
                number=number,
                cells=tuple(cell.value for cell in cells),
                hidden=bool(dim is not None and dim.hidden),
                cached_formula_columns=tuple(cached),
                uncached_formula_columns=tuple(uncached),
            )
        )
    hidden = sorted(_hidden_columns(values) & used_columns)
    return RawSheet(rows=tuple(rows), hidden_columns=tuple(hidden))


def _legacy_rows(ws: xlrd.sheet.Sheet, datemode: int) -> RawSheet:
    _check_dimensions(ws.nrows, ws.ncols)
    rows = []
    used_columns: set[int] = set()
    for index in range(ws.nrows):
        cells: list[object] = []
        missing: list[int] = []
        for col, cell in enumerate(ws.row(index)):
            value = cell.value
            if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                value = None
            elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                value = bool(value)
            elif cell.ctype == xlrd.XL_CELL_DATE:
                value = xlrd.xldate_as_datetime(value, datemode)
            elif cell.ctype == xlrd.XL_CELL_ERROR:
                raise ReadError(f"row {index + 1}, column {col + 1}: Excel cell error")
            elif cell.ctype == xlrd.XL_CELL_TEXT and value == "":
                # BIFF returns an empty string for a formula without a usable result.
                missing.append(col)
            cells.append(value)
            if value is not None:
                used_columns.add(col)
        info = ws.rowinfo_map.get(index)
        rows.append(
            RawRow(
                index + 1,
                tuple(cells),
                bool(info and info.hidden),
                uncached_formula_columns=tuple(missing),
            )
        )
    hidden = tuple(
        sorted(c for c, info in ws.colinfo_map.items() if info.hidden and c in used_columns)
    )
    return RawSheet(tuple(rows), hidden)


def _legacy_has_data(ws: xlrd.sheet.Sheet) -> bool:
    _check_dimensions(ws.nrows, ws.ncols)
    return any(
        kind not in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
        for row in range(ws.nrows)
        for kind in ws.row_types(row)
    )


def _read_legacy(path: Path, sheet: str | None) -> RawSheet:
    try:
        with xlrd.open_workbook(
            file_contents=path.read_bytes(),
            on_demand=True,
            formatting_info=True,
            ragged_rows=True,
            logfile=io.StringIO(),
        ) as book:
            names = book.sheet_names()
            populated = (name for name in names if _legacy_has_data(book.sheet_by_name(name)))
            name = _pick_sheet(names, populated, sheet)
            return _legacy_rows(book.sheet_by_name(name), book.datemode)
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError(f"could not read legacy workbook ({type(exc).__name__})") from exc


def worksheet_names(path: Path) -> list[str]:
    """List worksheets without loading their account data into the browser."""
    if check_file(path) == ".xls":
        try:
            with xlrd.open_workbook(
                file_contents=path.read_bytes(), on_demand=True, logfile=io.StringIO()
            ) as book:
                return list(book.sheet_names())
        except Exception as exc:
            raise ReadError(f"could not read legacy workbook ({type(exc).__name__})") from exc
    if not openpyxl.xml.DEFUSEDXML:
        raise ReadError("refusing to parse Excel XML: defusedxml is not active")
    _check_zip(path)
    try:
        book = load_workbook(io.BytesIO(path.read_bytes()), read_only=True, keep_links=False)
        try:
            return [sheet.title for sheet in book.worksheets]
        finally:
            book.close()
    except Exception as exc:
        raise ReadError(f"could not read workbook ({type(exc).__name__})") from exc


def read_excel(path: Path, sheet: str | None = None) -> RawSheet:
    """Read saved values from one Excel worksheet without running formulas or macros."""
    if path.suffix.lower() == ".xls":
        return _read_legacy(path, sheet)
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
        formula_sheets = _worksheets(formulas_wb)
        populated = (name for name, ws in formula_sheets.items() if _has_data(ws))
        name = _pick_sheet(list(worksheets), populated, sheet)
        return _sheet_rows(worksheets[name], formula_sheets[name])
    finally:
        values_wb.close()
        formulas_wb.close()
