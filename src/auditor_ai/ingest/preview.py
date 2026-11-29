"""What a file holds, for the reviewer to look at before anything is imported.

``preview_file`` reads the file with the same safe reader as the import (size, row, column
and zip caps; formulas never evaluated) and describes every worksheet: its name, whether it
is hidden, what kind of content it has, the row that looks like the column titles, the
columns recognised on it, and its first rows as text. It decides nothing: the reviewer
confirms the worksheet and every column on the import screen, and the import then validates
that choice. A CSV file is described as one unnamed sheet.

``suggested`` is the worksheet the screen opens on: the only one that could be the trial
balance, or the only one holding anything. With two candidates, or none among several
sheets, nothing is suggested and the reviewer must choose.

The cells are client data: the preview goes to the reviewer's page and is never logged.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from auditor_ai.ingest.headers import HeaderError
from auditor_ai.ingest.layout import RememberedLayout, detect_layout, remembered_for
from auditor_ai.ingest.loader import IngestError, _read_csv_with_header
from auditor_ai.ingest.reader import (
    XLS_SUFFIX,
    RawSheet,
    ReadError,
    check_file,
    read_excel_sheets,
    read_xls_sheets,
)

PREVIEW_ROWS = 30
PREVIEW_COLUMNS = 26
"""How much of a sheet the preview shows: enough to see the titles and the first accounts."""
CELL_TEXT_MAX = 60


class SheetKind(StrEnum):
    TABLE = "table"
    """A row names every column a trial balance needs."""
    PARTIAL = "partial"
    """A row names some of them: it may be a trial balance with other column titles."""
    OTHER = "other"
    """It holds something, and no row looks like the titles of a trial balance."""
    EMPTY = "empty"
    TOO_LARGE = "too_large"
    """Over the row or column limit: not read, and it cannot be imported."""


class PreviewRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int
    """The row's number as Excel shows it."""
    cells: tuple[str, ...]


class SheetPreview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    """The worksheet's name exactly as stored: what the import is asked for. Empty for CSV."""
    label: str
    """The name without control or invisible characters, for the screen."""
    hidden: bool
    kind: SheetKind
    header_row: int | None
    """The row that looks like the column titles, as Excel numbers it; None when none does."""
    columns: dict[str, int]
    """Field to 0-based column, for the fields recognised on that row without doubt."""
    width: int
    """How many columns the preview shows."""
    rows: tuple[PreviewRow, ...]
    titles: tuple[str, ...] = ()
    """Each column's title for the column lists: with two title rows, the group title and
    its own ("End Balance · Debit"); empty when no row looks like the titles."""
    messages: tuple[str, ...] = ()
    """Why a column was not pre-selected, as sentences for the accountant."""
    remembered: RememberedLayout | None = None
    """The layout confirmed at this client's last import of a file with the same titles:
    the screen opens on it, still for confirmation."""


class FilePreview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    workbook: bool
    """False for a CSV file, which has one unnamed sheet."""
    sheets: tuple[SheetPreview, ...]
    suggested: str | None
    """The name of the sheet the screen opens on; None when the reviewer must choose."""


def _clean(text: str) -> str:
    """Text for the screen: no control or invisible format characters."""
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    text = _clean(value if isinstance(value, str) else str(value)).strip()
    return text if len(text) <= CELL_TEXT_MAX else text[: CELL_TEXT_MAX - 1] + "…"


def _describe(sheet: RawSheet, saved: Mapping[str, RememberedLayout] | None = None) -> SheetPreview:
    guess = detect_layout(sheet.rows)
    if sheet.too_large is not None:
        kind = SheetKind.TOO_LARGE
    elif not sheet.has_data:
        kind = SheetKind.EMPTY
    elif guess.complete:
        kind = SheetKind.TABLE
    else:
        kind = SheetKind.PARTIAL if guess.row_index is not None else SheetKind.OTHER
    shown = sheet.rows[:PREVIEW_ROWS]
    used = [i for row in shown for i, cell in enumerate(row.cells) if _cell_text(cell)]
    width = min(max(used, default=-1) + 1, PREVIEW_COLUMNS)
    rows = tuple(
        PreviewRow(
            number=row.number,
            cells=tuple(_cell_text(cell) for cell in (*row.cells, *[None] * width)[:width]),
        )
        for row in shown
    )
    header_row = sheet.rows[guess.row_index].number if guess.row_index is not None else None
    return SheetPreview(
        name=sheet.name,
        label=_clean(sheet.name),
        hidden=sheet.hidden,
        kind=kind,
        header_row=header_row,
        columns=dict(guess.columns),
        width=width,
        rows=rows,
        titles=tuple(_cell_text(t) for t in guess.titles[:width]),
        messages=guess.messages,
        remembered=remembered_for(sheet.rows, saved or {}, width),
    )


def _suggested(sheets: Sequence[SheetPreview]) -> str | None:
    """The one sheet that could be the trial balance, when no other sheet could be; else the
    only sheet that holds anything; else nothing."""
    candidates = [s for s in sheets if s.kind in (SheetKind.TABLE, SheetKind.PARTIAL)]
    if len(candidates) == 1 and candidates[0].kind is SheetKind.TABLE:
        return candidates[0].name
    with_data = [s for s in sheets if s.kind is not SheetKind.EMPTY]
    if len(with_data) == 1 and with_data[0].kind is not SheetKind.TOO_LARGE:
        return with_data[0].name
    return None


def raw_sheets(path: Path | str, encoding: str = "utf-8") -> tuple[bool, tuple[RawSheet, ...]]:
    """Every worksheet of a CSV or Excel file as the safe reader gives it, and whether the
    file is a workbook (a CSV file is one unnamed sheet). Raises ``IngestError`` when it
    cannot be read at all."""
    path = Path(path)
    try:
        suffix = check_file(path)
        if suffix == ".csv":
            sheet, _, _ = _read_csv_with_header(path, encoding)
            return False, (sheet,)
        raw = read_xls_sheets(path) if suffix == XLS_SUFFIX else read_excel_sheets(path)
    except (ReadError, HeaderError) as exc:
        raise IngestError([str(exc)]) from exc
    return True, raw


def describe_sheets(
    workbook: bool,
    raw: Sequence[RawSheet],
    remembered: Mapping[str, RememberedLayout] | None = None,
) -> FilePreview:
    """What ``raw_sheets`` read, described for the import screen."""
    sheets = tuple(_describe(sheet, remembered) for sheet in raw)
    if not workbook:
        return FilePreview(workbook=False, sheets=sheets, suggested="")
    if all(sheet.kind is SheetKind.EMPTY for sheet in sheets):
        raise IngestError(["workbook contains no data"])
    return FilePreview(workbook=True, sheets=sheets, suggested=_suggested(sheets))


def preview_file(
    path: Path | str,
    *,
    encoding: str = "utf-8",
    remembered: Mapping[str, RememberedLayout] | None = None,
) -> FilePreview:
    """Describe a CSV or Excel file. ``remembered`` is the client's confirmed layouts by
    ``layout.layout_key``. Raises ``IngestError`` when it cannot be read at all."""
    workbook, raw = raw_sheets(path, encoding)
    return describe_sheets(workbook, raw, remembered)
