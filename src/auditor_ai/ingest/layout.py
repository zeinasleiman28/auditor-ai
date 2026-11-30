"""Recognise how an export is laid out, beyond one row of column titles (the import screen).

``guess_header`` reads one row of titles. Some exports need more, and this module reads it,
deterministically (no model):

* **Two title rows.** Group titles ("Initial Balance", "From 01/01/2025 to 31/12/2025",
  "End Balance") sit above "Debit" and "Credit" under each group. A group title covers its
  column and the columns to its right until the next title (a merged cell keeps its text in
  the first column only). Each column's title is its group title and its own, and the debit
  and credit of the closing group are preferred.
* **The closing pair is confirmed.** When an opening, a movement and a closing pair are all
  there, opening plus movement must equal closing on every row (net of debit and credit, in
  ``Decimal``). If one row does not, or an amount cannot be read, no pair is pre-selected and
  the screen says why: the opening balance is never taken for the closing one.
* **Code and name in one cell.** An account column whose every value is a code followed by a
  name ("10110000 Subscribed capital") is chosen as both the code and the name; the import
  splits each cell (``headers.CODE_AND_NAME``).
* **Currency.** A column titled as a currency is pre-selected only when what it holds are
  currency codes; with none, the open engagement's currency is used.
* **The layout of the client's last import.** ``layout_key`` is a hash of the title rows
  (digits masked, so next year's dates match); a confirmed layout is saved under it and
  offered again, still for confirmation.

Everything here only pre-fills the screen: the reviewer confirms each column, and the
import validates the choice. Messages name rows and columns, never a value.
"""

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from auditor_ai.ingest.amounts import (
    ENGLISH,
    FRENCH_POINT,
    FRENCH_SPACE,
    AmountError,
    NumberFormat,
    parse_amount,
)
from auditor_ai.ingest.headers import (
    CODE_AND_NAME,
    FIELDS,
    HEADER_ALIASES,
    HEADER_SCAN_ROWS,
    guess_header,
    layout_problem,
    normalize_header,
)
from auditor_ai.ingest.reader import RawRow

GROUP_ROWS_ABOVE = 3
"""How far above the "Debit"/"Credit" row the group titles are looked for."""
ROLL_FORWARD_PLACES = 6
"""Decimal places accepted while checking the roll-forward: the currency is not known yet,
and the check compares exact sums, so a generous limit loses nothing."""
NUMBER_FORMATS: tuple[NumberFormat, ...] = (ENGLISH, FRENCH_SPACE, FRENCH_POINT)
CURRENCY_CODE = re.compile(r"^[A-Za-z]{3}$")
TOTAL_FIRST_WORDS = frozenset(
    {"total", "totals", "subtotal", "sub-total", "sous-total", "مجموع", "المجموع", "إجمالي"}
    | {"الإجمالي", "grand"}
)
"""First words of a totals or subtotal label, which an account column may also hold."""
_DIGITS = re.compile(r"\d+")


class Group(StrEnum):
    OPENING = "opening"
    MOVEMENT = "movement"
    CLOSING = "closing"


GROUP_TITLES: Mapping[Group, frozenset[str]] = {
    Group.OPENING: frozenset(
        {
            "initial balance",
            "opening balance",
            "beginning balance",
            "balance brought forward",
            "solde initial",
            "solde d'ouverture",
            "solde à nouveau",
            "solde a nouveau",
            "الرصيد الافتتاحي",
            "الرصيد الأولي",
            "رصيد أول المدة",
        }
    ),
    Group.MOVEMENT: frozenset(
        {
            "movement",
            "movements",
            "period movement",
            "transactions",
            "mouvement",
            "mouvements",
            "mouvements de la période",
            "الحركة",
            "حركة الفترة",
        }
    ),
    Group.CLOSING: frozenset(
        {
            "end balance",
            "ending balance",
            "closing balance",
            "final balance",
            "solde final",
            "solde de clôture",
            "solde de cloture",
            "الرصيد الختامي",
            "رصيد آخر المدة",
        }
    ),
}
"""Group titles, already normalised (``normalize_header``)."""
PERIOD_TITLE = re.compile(r"^(from .+ to .+|du .+ au .+|من .+ (إلى|الى) .+)$")
"""A movement group titled by its dates: "From 01/01/2025 to 31/12/2025"."""


@dataclass(frozen=True)
class Layout:
    """What the screen is pre-filled with for one worksheet."""

    row_index: int | None
    """The row of the column titles (the lower one when there are two), as an index."""
    columns: Mapping[str, int]
    complete: bool
    titles: tuple[str, ...]
    """Each column's title as the screen names it: the group title and its own."""
    messages: tuple[str, ...] = ()
    """Why something was not pre-selected, as sentences for the accountant."""
    checked_and_failed: bool = False
    """The closing pair was named by its titles and the figures contradict it (opening plus
    movement does not equal closing, or an amount cannot be read). No other reading of the
    worksheet may then be offered in its place."""


Column = Annotated[int, Field(ge=0, le=16383)]


class RememberedLayout(BaseModel):
    """A layout the accountant confirmed for one client's file, kept to pre-fill the next."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    header_row: Annotated[int, Field(ge=1)]
    columns: dict[str, Column]
    balance_sign: str | None = None

    @model_validator(mode="after")
    def _a_whole_layout(self) -> "RememberedLayout":
        unknown = set(self.columns) - set(FIELDS)
        if unknown:
            raise ValueError("unknown column field")
        if layout_problem(self.columns) is not None:
            raise ValueError("not a whole layout")
        if self.balance_sign not in (None, "debit_positive", "credit_positive"):
            raise ValueError("unknown balance sign")
        return self


def _text(cell: object) -> str:
    return "" if cell is None else str(cell).strip()


def _group_of(title: str) -> Group | None:
    text = normalize_header(title)
    for group, titles in GROUP_TITLES.items():
        if text in titles:
            return group
    return Group.MOVEMENT if PERIOD_TITLE.match(text) else None


def _filled(cells: Sequence[object], width: int) -> list[str]:
    """A group row with each title carried to the right until the next one (merged cells)."""
    out, current = [], ""
    for i in range(width):
        text = _text(cells[i]) if i < len(cells) else ""
        current = text or current
        out.append(current)
    return out


def _cell(rows: Sequence[RawRow], index: int, column: int) -> object:
    cells = rows[index].cells
    return cells[column] if column < len(cells) else None


def layout_key(rows: Sequence[Sequence[object]], header_index: int) -> str:
    """A hash of every row from the first to the title row: their text normalised, trailing
    empty cells dropped and every run of digits masked (a date in a title changes each year,
    the layout does not). The titles themselves are never stored, only this hash."""
    lines = []
    for row in rows[: header_index + 1]:
        cells = [normalize_header(cell) for cell in row]
        while cells and not cells[-1]:
            cells.pop()
        lines.append("\t".join(cells))
    text = _DIGITS.sub("0", "\n".join(lines))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- Two title rows -----------------------------------------------------------------


def _side_columns(cells: Sequence[str], side: str) -> list[int]:
    return [i for i, cell in enumerate(cells) if cell in HEADER_ALIASES[side]]


def _pairs_row(rows: Sequence[RawRow]) -> int | None:
    """The first row, among the first 20, with two or more debit and two or more credit titles."""
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cells = [normalize_header(cell) for cell in row.cells]
        if len(_side_columns(cells, "debit")) > 1 and len(_side_columns(cells, "credit")) > 1:
            return index
    return None


def _group_row(
    rows: Sequence[RawRow], index: int, sides: Sequence[int]
) -> tuple[int, list[str]] | None:
    """The nearest row above ``index`` whose titles name a group over a debit or credit column,
    and its titles carried to the right; None when no such row is close above."""
    width = max(sides) + 1
    for above in range(index - 1, max(-1, index - 1 - GROUP_ROWS_ABOVE), -1):
        filled = _filled(rows[above].cells, width)
        if any(_group_of(filled[c]) is not None for c in sides):
            return above, filled
    return None


def _titles(rows: Sequence[RawRow], index: int, groups: Sequence[str] | None) -> tuple[str, ...]:
    own = [_text(cell) for cell in rows[index].cells]
    if groups is None:
        return tuple(own)
    width = max(len(own), len(groups))
    out = []
    for i in range(width):
        parts = [groups[i] if i < len(groups) else "", own[i] if i < len(own) else ""]
        out.append(" · ".join(p for p in parts if p))
    return tuple(out)


def _amount(value: object, fmt: NumberFormat) -> Decimal:
    amount, _ = parse_amount(value, number_format=fmt, minor_unit=ROLL_FORWARD_PLACES)
    return amount


def _first_break(
    rows: Sequence[RawRow], index: int, pairs: Mapping[Group, tuple[int, int]], fmt: NumberFormat
) -> tuple[str, int] | None:
    """The first row below the titles where opening + movement differs from closing
    (``("differs", row)``) or an amount cannot be read (``("unreadable", row)``)."""
    columns = [c for group in Group for c in pairs[group]]
    for i in range(index + 1, len(rows)):
        cells = [_cell(rows, i, c) for c in columns]
        if all(_text(cell) == "" for cell in cells):
            continue
        try:
            net = {
                g: _amount(_cell(rows, i, pairs[g][0]), fmt)
                - _amount(_cell(rows, i, pairs[g][1]), fmt)
                for g in Group
            }
        except AmountError:
            return ("unreadable", rows[i].number)
        if net[Group.OPENING] + net[Group.MOVEMENT] != net[Group.CLOSING]:
            return ("differs", rows[i].number)
    return None


def _roll_forward_problem(
    rows: Sequence[RawRow], index: int, pairs: Mapping[Group, tuple[int, int]]
) -> str | None:
    """None when, read in one of the number formats, every row rolls forward; otherwise why
    not, for the accountant."""
    breaks = []
    for fmt in NUMBER_FORMATS:
        found = _first_break(rows, index, pairs, fmt)
        if found is None:
            return None
        breaks.append(found)
    differs = [row for kind, row in breaks if kind == "differs"]
    if differs:
        return (
            f"Opening balance plus the movement does not equal the closing balance on row "
            f"{min(differs)}, so the closing balance columns are not chosen for you. Check the "
            "file, or choose the debit and credit columns yourself."
        )
    return (
        f"An amount on row {min(row for _, row in breaks)} cannot be read, so the closing "
        "balance columns could not be confirmed. Choose the debit and credit columns yourself."
    )


def _field_columns(own: Sequence[str], groups: Sequence[str] | None) -> dict[str, int]:
    """Code, name, currency and balance, each named by exactly one column: by its own title,
    or, when that is empty, by the title above it (a title merged over two rows)."""
    width = max(len(own), len(groups or ()))
    padded = [*(groups or ()), *[""] * width][:width]
    above = [normalize_header(title) for title in padded]
    titles = [own[i] if i < len(own) and own[i] else above[i] for i in range(width)]
    columns = {}
    for field in ("code", "name", "currency", "balance"):
        found = [i for i, title in enumerate(titles) if title in HEADER_ALIASES[field]]
        if len(found) == 1:
            columns[field] = found[0]
    return columns


def _grouped(rows: Sequence[RawRow]) -> Layout | None:
    """The layout of an export with repeated debit/credit pairs under group titles."""
    index = _pairs_row(rows)
    if index is None:
        return None
    own = [normalize_header(cell) for cell in rows[index].cells]
    debits, credits = _side_columns(own, "debit"), _side_columns(own, "credit")
    found = _group_row(rows, index, debits + credits)
    groups = found[1] if found is not None else None
    # Titles carried right only over the amount columns: a title over the code is not a group.
    raw_above = [_text(cell) for cell in rows[found[0]].cells] if found is not None else []
    shown = None
    if groups is not None:
        sides = set(debits + credits)
        width = max(len(groups), len(raw_above))
        shown = [
            (groups[i] if i in sides else raw_above[i] if i < len(raw_above) else "")
            for i in range(width)
        ]
    columns = _field_columns(own, shown)
    titles = _titles(rows, index, shown)
    pairs: dict[Group, tuple[int, int]] = {}
    for group in Group:
        d = [c for c in debits if groups is not None and _group_of(groups[c]) is group]
        c_ = [c for c in credits if groups is not None and _group_of(groups[c]) is group]
        if len(d) == 1 and len(c_) == 1:
            pairs[group] = (d[0], c_[0])
    message = None
    failed = False
    if Group.CLOSING not in pairs:
        message = (
            "This worksheet has several debit and credit columns, and no title above them says "
            "which hold the closing balance. Choose the debit and credit columns yourself."
        )
    elif Group.OPENING in pairs and Group.MOVEMENT in pairs:
        message = _roll_forward_problem(rows, index, pairs)
        failed = message is not None
    if message is None:
        columns["debit"], columns["credit"] = pairs[Group.CLOSING]
        columns.pop("balance", None)
    return Layout(
        row_index=index,
        columns=columns,
        complete=False,
        titles=titles,
        messages=(message,) if message else (),
        checked_and_failed=failed,
    )


# --- Code and name in one cell; currency ----------------------------------------------


def _below(rows: Sequence[RawRow], index: int, column: int) -> list[object]:
    values = [_cell(rows, i, column) for i in range(index + 1, len(rows))]
    return [v for v in values if _text(v)]


def _is_total_label(value: object) -> bool:
    words = normalize_header(value).split()
    return bool(words) and words[0] in TOTAL_FIRST_WORDS


def _code_and_name(rows: Sequence[RawRow], index: int, column: int) -> bool:
    values = [v for v in _below(rows, index, column) if not _is_total_label(v)]
    return bool(values) and all(
        isinstance(v, str) and CODE_AND_NAME.match(v) is not None for v in values
    )


def _with_split(rows: Sequence[RawRow], layout: Layout) -> Layout:
    """Code and name chosen in one column when that column holds both, and only one of the
    two (or neither) has a column of its own."""
    index, columns = layout.row_index, dict(layout.columns)
    if index is None or ("code" in columns and "name" in columns):
        return layout
    if "code" in columns or "name" in columns:
        candidates = [columns.get("code", columns.get("name", -1))]
    else:
        used = set(columns.values())
        width = max(len(rows[index].cells), len(layout.titles))
        candidates = [c for c in range(width) if c not in used]
    for column in candidates:
        if _code_and_name(rows, index, column):
            columns["code"] = columns["name"] = column
            return replace(layout, columns=columns)
    return layout


def _with_currency_check(rows: Sequence[RawRow], layout: Layout) -> Layout:
    """A currency column only when it holds currency codes; else none, and the engagement's
    currency is used."""
    column = layout.columns.get("currency")
    if layout.row_index is None or column is None:
        return layout
    values = _below(rows, layout.row_index, column)
    if values and all(isinstance(v, str) and CURRENCY_CODE.match(v.strip()) for v in values):
        return layout
    columns = {f: c for f, c in layout.columns.items() if f != "currency"}
    message = (
        f"Column {get_column_letter(column + 1)} has a currency title but does not hold "
        "currency codes, so it is not chosen; the engagement's currency is used."
    )
    return replace(layout, columns=columns, messages=(*layout.messages, message))


def detect_layout(rows: Sequence[RawRow]) -> Layout:
    """The pre-fill for one worksheet. Never raises."""
    base = guess_header([row.cells for row in rows])
    grouped = None if base.complete else _grouped(rows)
    if grouped is not None:
        layout = grouped
    else:
        titles = _titles(rows, base.row_index, None) if base.row_index is not None else ()
        layout = Layout(base.row_index, dict(base.columns), base.complete, titles)
    layout = _with_currency_check(rows, _with_split(rows, layout))
    complete = layout.row_index is not None and layout_problem(layout.columns) is None
    return replace(layout, complete=complete)


def remembered_for(
    rows: Sequence[RawRow], saved: Mapping[str, RememberedLayout], width: int
) -> RememberedLayout | None:
    """The saved layout whose title rows match this worksheet's, with every column inside
    what the screen shows; None when there is none."""
    if not saved:
        return None
    cells = [r.cells for r in rows[:HEADER_SCAN_ROWS]]
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        found = saved.get(layout_key(cells, index))
        if (
            found is not None
            and found.header_row == row.number
            and all(c < width for c in found.columns.values())
        ):
            return found
    return None
