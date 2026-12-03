"""Read a worksheet by what it holds, and prove the reading (plan of 29 Nov, step 1).

``headers`` and ``layout`` recognise column titles they have seen before. A firm's export
often has others ("DB LL", "CR Bal LL", an account-code column with no title at all), and
then the accountant was asked for every column. This module does not need the titles:

* **The account codes** are the column of unique whole numbers, preferring the one in which
  a shorter code is the start of the codes under it; **the names** are the text column
  beside it. A column holding a code and a name in each cell is read as both.
* **The amounts** are the columns of numbers. Their titles are read by their parts: a side
  ("DB", "Dr", "CR", "مدين"), a kind ("Bal", "Solde", "Opening", "Mvt") and a currency mark
  ("LL", "L.L.", "LBP", "USD", "$"), so "DB Bal LL" is debit, closing balance, Lebanese
  pounds. A column after a debit column whose title names no side is its credit.
* **The closing pair.** With several debit and credit pairs, the one titled as a balance is
  used; with no such title, the one pair that balances and in which no row has both sides
  filled. Which column is the debit is never guessed: it comes from a title.

Then the reading is **proven**: the worksheet is imported with those columns by the unchanged
loader (``loader.load_sheet``). Debits equal credits, every summary account equals its
sub-accounts, a totals row equals the sum of the accounts. ``Reading.proven`` is True only
when all of that held. When it did not, ``errors`` holds the loader's own messages (row
numbers, never a value) and ``questions`` what could not be decided, as sentences for the
accountant.

What is never proven here: the sign of a single balance column (a file with the sign
reversed balances equally well), and which of two untitled columns is the debit.

No model, no guess between equals, and nothing is logged: the cells are client data.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import pairwise

from openpyxl.utils import get_column_letter

from auditor_ai.ingest.amounts import ENGLISH, AmountError, NumberFormat, parse_amount
from auditor_ai.ingest.headers import (
    BALANCE_FIELD,
    CODE_AND_NAME,
    HEADER_ALIASES,
    HEADER_SCAN_ROWS,
    layout_problem,
    normalize_header,
)
from auditor_ai.ingest.layout import CURRENCY_CODE, detect_layout
from auditor_ai.ingest.loader import (
    BalanceSign,
    IngestError,
    IngestOptions,
    IngestResult,
    load_sheet,
)
from auditor_ai.ingest.reader import RawRow, RawSheet
from auditor_ai.ingest.validate import ALL, ASK_SUMMARY, Candidate, SummaryAnswer

TOTALS_NOTES = ("totals row skipped", "no account name, and its amounts equal")
"""The loader's notes for a totals row that was checked against the accounts."""
MAX_WIDTH = 60
"""Columns looked at: a trial balance is never wider."""
MOSTLY = Decimal("0.9")
"""The share of a column's cells that must be codes (or names) for it to be that column."""
PLACES = 6
TRIAL_CURRENCY = "USD"
"""The currency a reading is proven under when neither the file nor the engagement names
one. It never reaches a trial balance: the import itself needs a real currency."""

_TOKEN = re.compile(r"l\.\s?l\.?|ل\.\s?ل\.?|us\$|\$|€|[^\W\d_]+")
DEBIT_WORDS = frozenset(
    {"db", "dr", "deb", "debit", "debits", "débit", "débits", "debiteur", "débiteur"}
    | {"مدين", "المدين"}
)
CREDIT_WORDS = frozenset(
    {"cr", "cred", "credit", "credits", "crédit", "crédits", "crediteur", "créditeur"}
    | {"دائن", "الدائن"}
)
CLOSING_WORDS = frozenset(
    {"bal", "balance", "balances", "solde", "soldes", "closing", "end", "ending", "final"}
    | {"رصيد", "الرصيد"}
)
OPENING_WORDS = frozenset(
    {"opening", "initial", "beginning", "open", "ouverture", "افتتاحي", "الافتتاحي"}
)
MOVEMENT_WORDS = frozenset(
    {"movement", "movements", "mvt", "mouvement", "mouvements", "turnover", "period"}
    | {"حركة", "الحركة"}
)
CURRENCY_MARKS: Mapping[str, str] = {
    "ll": "LBP",
    "l.l": "LBP",
    "l.l.": "LBP",
    "lbp": "LBP",
    "ل.ل": "LBP",
    "ل.ل.": "LBP",
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
}
"""A currency named inside a column title, already normalised, to its ISO code."""

NO_SIDES = (
    "The columns of amounts have no title that says which is the debit and which is the "
    "credit. Choose the debit and credit columns."
)
NO_TITLES = "No row of column titles was found above the accounts. Choose the row and the columns."
SUMMARY_ROWS = (
    "Some rows may be totals of the accounts under them. Say whether they are summary rows "
    "before importing."
)
TWO_CURRENCIES = (
    "The debit and the credit column name two different currencies. Choose the columns, "
    "then the currency."
)


@dataclass(frozen=True)
class Outcome:
    """What the worksheet imports to under one answer about its summary rows."""

    adds_up: bool
    """The import accepts it: debits equal credits and every row can be read."""
    accounts: int = 0
    total_debit: Decimal | None = None
    """None when the file is not read, or holds several currencies."""
    total_credit: Decimal | None = None
    totals_checked: bool = False
    """The file's own totals row equals the accounts read this way. It corroborates the
    answer and never replaces it (ADR 0019)."""
    summary_accounts: int = 0
    detail: int = 0


@dataclass(frozen=True)
class SummaryQuestion:
    """Rows that may be summary accounts, and what each answer imports to."""

    candidates: tuple[tuple[int, Candidate], ...]
    """Each candidate with its row number."""
    set_aside: Outcome
    kept: Outcome


@dataclass(frozen=True)
class Reading:
    """What one worksheet was read as, and whether that reading was checked: the import
    accepted it. That shows the debits equal the credits; it does not show that the right
    columns were read (ADR 0019)."""

    header_row: int | None = None
    """The row of the column titles, as Excel numbers it."""
    columns: Mapping[str, int] | None = None
    """Field to 0-based column; None when no trial balance could be made out."""
    currency: str | None = None
    """The currency named in the titles of the columns read; None when they name none."""
    proven: bool = False
    accounts: int = 0
    """Accounts read once the summary accounts were set aside."""
    summary_accounts: int = 0
    totals_checked: bool = False
    detail: int = 0
    """The length of the longest account code: how detailed this worksheet is."""
    same_as: tuple[int, int] | None = None
    """Another debit and credit pair that gives the same balance on every row."""
    inferred_credit: int | None = None
    """The credit column, when its title named no side and it follows the debit column."""
    questions: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    """What the reader set aside and why (a currency title over amounts), for the screen."""
    total_debit: Decimal | None = field(default=None, compare=False)
    """The control totals of what was read; None when not read, or in several currencies."""
    total_credit: Decimal | None = field(default=None, compare=False)
    balance_agrees: bool = field(default=False, compare=False)
    """A balance column beside the debit and credit read agrees with them on every row."""
    summary: SummaryQuestion | None = field(default=None, compare=False)
    """Set when the worksheet holds rows that may be summary accounts and nobody has said
    whether they are: the reading is then not checked, and this is the question."""


@dataclass(frozen=True)
class _Title:
    side: str | None = None
    kind: str | None = None
    currency: str | None = None


@dataclass(frozen=True)
class _Pair:
    debit: int
    credit: int
    kind: str | None
    currencies: frozenset[str]
    inferred: bool = False


def title_parts(cell: object) -> _Title:
    """A column title by its parts: the side, the kind of amount and the currency it names."""
    tokens = [t.replace(" ", "") for t in _TOKEN.findall(normalize_header(cell))]
    words = set(tokens)
    side = "debit" if words & DEBIT_WORDS else "credit" if words & CREDIT_WORDS else None
    if words & DEBIT_WORDS and words & CREDIT_WORDS:
        side = None
    kind = (
        "opening"
        if words & OPENING_WORDS
        else "movement"
        if words & MOVEMENT_WORDS
        else "closing"
        if words & CLOSING_WORDS
        else None
    )
    named = {CURRENCY_MARKS[t] for t in tokens if t in CURRENCY_MARKS}
    return _Title(side, kind, next(iter(named)) if len(named) == 1 else None)


def _blank(cell: object) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


def _code(cell: object) -> str | None:
    """The cell as an account code: a whole number, as text or as a number."""
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int):
        return str(cell) if cell >= 0 else None
    if isinstance(cell, float):
        return str(int(cell)) if cell.is_integer() and cell >= 0 else None
    if isinstance(cell, str) and re.fullmatch(r"\d+", cell.strip()):
        return cell.strip()
    return None


def _number(cell: object, fmt: NumberFormat) -> Decimal | None:
    """The cell as an amount (a blank is zero); None when it is not one."""
    if isinstance(cell, bool):
        return None
    try:
        return parse_amount(cell, number_format=fmt, minor_unit=PLACES)[0]
    except AmountError:
        return None


def _is_text(cell: object, fmt: NumberFormat) -> bool:
    return isinstance(cell, str) and not _blank(cell) and _number(cell, fmt) is None


class _Grid:
    """The worksheet's cells by row index and column, a blank beyond a row's end."""

    def __init__(self, rows: Sequence[RawRow], fmt: NumberFormat) -> None:
        self.rows = rows
        self.fmt = fmt
        self.width = min(max((len(r.cells) for r in rows), default=0), MAX_WIDTH)

    def at(self, i: int, c: int) -> object:
        cells = self.rows[i].cells
        return cells[c] if c < len(cells) else None

    def column(self, c: int, indexes: Sequence[int]) -> list[object]:
        return [self.at(i, c) for i in indexes]


def _amount_titled(grid: _Grid) -> set[int]:
    """Columns one of whose first cells is titled as a side or a kind of amount."""
    found = set()
    for c in range(grid.width):
        for i in range(min(len(grid.rows), HEADER_SCAN_ROWS)):
            cell = grid.at(i, c)
            parts = title_parts(cell) if isinstance(cell, str) else _Title()
            if parts.side is not None or parts.kind is not None:
                found.add(c)
    return found


def _has_hierarchy(codes: Sequence[str]) -> bool:
    ordered = sorted(codes)
    return any(b.startswith(a) for a, b in pairwise(ordered))


def _name_beside(grid: _Grid, c: int, indexes: Sequence[int]) -> int | None:
    """The nearest column to the right, else to the left, holding anything on the account
    rows, when what it holds there is text."""
    for columns in (range(c + 1, grid.width), range(c - 1, -1, -1)):
        for n in columns:
            cells = grid.column(n, indexes)
            if all(_blank(cell) for cell in cells):
                continue
            texts = sum(_is_text(cell, grid.fmt) for cell in cells)
            if texts >= MOSTLY * len(indexes):
                return n
            break
    return None


def _code_and_name(grid: _Grid, skip: set[int]) -> tuple[int, int, list[int]] | None:
    """The code column, the name column and the rows that hold an account."""
    best: tuple[tuple[bool, bool, int], int, int, list[int]] | None = None
    for c in range(grid.width):
        if c in skip:
            continue
        found = [(i, code) for i in range(len(grid.rows)) if (code := _code(grid.at(i, c)))]
        if len(found) < 2:  # noqa: PLR2004 (one number is not a column of codes)
            continue
        indexes = [i for i, _ in found]
        codes = [code for _, code in found]
        filled = sum(not _blank(grid.at(i, c)) for i in range(indexes[0], len(grid.rows)))
        if len(set(codes)) != len(codes) or len(codes) < MOSTLY * filled:
            continue
        name = _name_beside(grid, c, indexes)
        if name is None:
            continue
        titled = any(
            normalize_header(grid.at(i, c)) in HEADER_ALIASES["code"]
            for i in range(min(indexes[0], HEADER_SCAN_ROWS))
        )
        score = (titled, _has_hierarchy(codes), -c)
        if best is None or score > best[0]:
            best = (score, c, name, indexes)
    if best is not None:
        return best[1], best[2], best[3]
    return _one_cell_code_and_name(grid, skip)


def _one_cell_code_and_name(grid: _Grid, skip: set[int]) -> tuple[int, int, list[int]] | None:
    """A column whose cells each hold a code and then a name."""
    for c in range(grid.width):
        if c in skip:
            continue
        indexes = [
            i
            for i in range(len(grid.rows))
            if isinstance(cell := grid.at(i, c), str) and CODE_AND_NAME.match(cell)
        ]
        if len(indexes) < 2:  # noqa: PLR2004 (one cell is not a column)
            continue
        filled = sum(not _blank(grid.at(i, c)) for i in range(indexes[0], len(grid.rows)))
        if len(indexes) >= MOSTLY * filled:
            return c, c, indexes
    return None


def _title_row(grid: _Grid, first_account: int) -> int | None:
    """The nearest row above the accounts that holds titles: two cells of text, or one with
    no amount beside it (a labelled totals row has one and amounts)."""
    for i in range(first_account - 1, max(-1, first_account - 1 - HEADER_SCAN_ROWS), -1):
        cells = [grid.at(i, c) for c in range(grid.width)]
        texts = sum(_is_text(cell, grid.fmt) for cell in cells)
        numbers = sum(not _blank(cell) and not _is_text(cell, grid.fmt) for cell in cells)
        if texts > 1 or (texts == 1 and numbers == 0):
            return i
    return None


def _pairs(grid: _Grid, header: int, amounts: Sequence[int]) -> list[_Pair]:
    """Debit and credit columns side by side. A column after a debit column whose title
    names no side is its credit."""
    titles = {c: title_parts(grid.at(header, c)) for c in amounts}
    pairs: list[_Pair] = []
    k = 0
    while k + 1 < len(amounts):
        a, b = amounts[k], amounts[k + 1]
        ta, tb = titles[a], titles[b]
        kinds = {t.kind for t in (ta, tb) if t.kind is not None}
        sides = (ta.side, tb.side)
        if len(kinds) > 1 or sides not in (
            ("debit", "credit"),
            ("credit", "debit"),
            ("debit", None),
        ):
            k += 1
            continue
        debit, credit = (b, a) if sides == ("credit", "debit") else (a, b)
        currencies = frozenset(t.currency for t in (ta, tb) if t.currency is not None)
        kind = next(iter(kinds), None)
        pairs.append(_Pair(debit, credit, kind, currencies, inferred=tb.side is None))
        k += 2
    return pairs


class _Sums:
    """Sums of the amount columns over the accounts that are not summary accounts."""

    def __init__(self, grid: _Grid, code: int, indexes: Sequence[int]) -> None:
        self.grid = grid
        self.indexes = indexes
        codes = {i: _code(grid.at(i, code)) or str(grid.at(i, code)) for i in indexes}
        ordered = sorted(codes.values())
        parents = {a for a, b in pairwise(ordered) if b.startswith(a)}
        self.leaves = [i for i in indexes if codes[i] not in parents]
        self.detail = max((len(code) for code in codes.values()), default=0)

    def amount(self, i: int, c: int) -> Decimal:
        return _number(self.grid.at(i, c), self.grid.fmt) or Decimal(0)

    def balanced(self, pair: _Pair) -> bool:
        debit = sum((self.amount(i, pair.debit) for i in self.leaves), Decimal(0))
        credit = sum((self.amount(i, pair.credit) for i in self.leaves), Decimal(0))
        return debit == credit

    def one_side_per_row(self, pair: _Pair) -> bool:
        return not any(
            self.amount(i, pair.debit) and self.amount(i, pair.credit) for i in self.indexes
        )

    def same_net(self, one: _Pair, other: _Pair) -> bool:
        return all(
            self.amount(i, one.debit) - self.amount(i, one.credit)
            == self.amount(i, other.debit) - self.amount(i, other.credit)
            for i in self.indexes
        )


def _letters(pair: _Pair) -> str:
    return f"{get_column_letter(pair.debit + 1)} and {get_column_letter(pair.credit + 1)}"


def _closing(pairs: Sequence[_Pair], sums: _Sums) -> tuple[_Pair | None, str | None]:
    """The pair holding the closing balance, or why none can be named."""
    usable = [p for p in pairs if p.kind != "opening"]
    titled = [p for p in usable if p.kind == "closing"]
    if len(titled) == 1:
        return titled[0], None
    if not titled and len(usable) == 1:
        return usable[0], None
    candidates = titled or [p for p in usable if sums.balanced(p) and sums.one_side_per_row(p)]
    if len(candidates) == 1:
        return candidates[0], None
    if not usable:
        return None, NO_SIDES
    listed = "; ".join(_letters(p) for p in usable)
    return None, (
        f"This worksheet has several pairs of debit and credit columns ({listed}), and "
        "nothing says which one holds the closing balance. Choose the debit and credit columns."
    )


def _by_content(grid: _Grid) -> Reading:
    """The columns by what they hold; nothing is proven yet."""
    found = _code_and_name(grid, _amount_titled(grid))
    if found is None:
        return Reading()
    code, name, indexes = found
    header = _title_row(grid, indexes[0])
    if header is None:
        return Reading(questions=(NO_TITLES,))
    indexes = [i for i in indexes if i > header]
    columns: dict[str, int] = {"code": code, "name": name}
    amounts, currency_column = [], None
    for c in range(grid.width):
        if c in (code, name):
            continue
        cells = [cell for cell in grid.column(c, indexes) if not _blank(cell)]
        if not cells:
            continue
        if all(isinstance(cell, str) and CURRENCY_CODE.match(cell.strip()) for cell in cells):
            currency_column = c if currency_column is None else currency_column
        elif all(_number(cell, grid.fmt) is not None for cell in cells):
            amounts.append(c)
    if currency_column is not None:
        columns["currency"] = currency_column
    number = grid.rows[header].number
    sums = _Sums(grid, code, indexes)
    pairs = _pairs(grid, header, amounts)
    if not pairs and len(amounts) == 1:
        return Reading(number, {**columns, BALANCE_FIELD: amounts[0]}, detail=sums.detail)
    pair, question = _closing(pairs, sums)
    if pair is None:
        return Reading(number, columns, detail=sums.detail, questions=(question or NO_SIDES,))
    columns["debit"], columns["credit"] = pair.debit, pair.credit
    if len(pair.currencies) > 1:
        return Reading(number, columns, detail=sums.detail, questions=(TWO_CURRENCIES,))
    same = next(
        (
            (p.debit, p.credit)
            for p in pairs
            if p is not pair and p.kind != "opening" and sums.same_net(pair, p)
        ),
        None,
    )
    return Reading(
        header_row=number,
        columns=columns,
        currency=next(iter(pair.currencies), None),
        detail=sums.detail,
        same_as=same,
        inferred_credit=pair.credit if pair.inferred else None,
    )


def _by_titles(sheet: RawSheet, grid: _Grid) -> Reading | None:
    """What the known titles say (``layout.detect_layout``), when they say a whole layout.
    A layout whose own check failed (opening plus movement does not equal closing) is never
    replaced by another reading: its warning is the question."""
    layout = detect_layout(sheet.rows)
    if layout.row_index is None or not (layout.complete or layout.checked_and_failed):
        return None
    columns = dict(layout.columns)
    number = sheet.rows[layout.row_index].number
    if layout.checked_and_failed or not layout.complete:
        return Reading(number, columns, questions=tuple(layout.messages))
    named = {
        title_parts(grid.at(layout.row_index, columns[side])).currency
        for side in ("debit", "credit", BALANCE_FIELD)
        if side in columns
    } - {None}
    if len(named) > 1:
        return Reading(number, columns, questions=(TWO_CURRENCIES,))
    currency = next(iter(named), None)
    return Reading(number, columns, currency=currency, notes=tuple(layout.messages))


def prove(  # noqa: PLR0913 (the worksheet, the reading and how to read the amounts)
    sheet: RawSheet,
    reading: Reading,
    *,
    number_format: NumberFormat = ENGLISH,
    currency: str | None = None,
    balance_sign: BalanceSign | None = None,
    detect_parent_accounts: bool = True,
    summary_accounts: SummaryAnswer = None,
    accept_balance_difference: bool = False,
    column_currency: str | None = None,
) -> Reading:
    """Import the worksheet with the columns read, by the loader. A reading with a question
    is returned as it is, and so is one with one balance column unless its sign is given:
    the program never proves the sign, the accountant (or this client's last import) says
    it. A worksheet with rows that may be summary accounts, and no answer about them, comes
    back as a question with what each answer imports to (``Reading.summary``).
    ``accept_balance_difference`` is the import's own option: columns the accountant chose
    are read even when a balance column beside them differs, as the import reads them.
    ``column_currency`` is the currency a currency column must hold on every row (the
    import's rule: the engagement's); None reads the column as it stands."""
    columns = reading.columns
    one_balance = columns is not None and BALANCE_FIELD in columns
    if columns is None or reading.header_row is None or reading.questions:
        return reading
    if layout_problem(columns) is not None or (one_balance and balance_sign is None):
        return reading
    options = IngestOptions(
        currency=column_currency
        if "currency" in columns
        else reading.currency or currency or TRIAL_CURRENCY,
        number_format=number_format,
        header_row=reading.header_row,
        columns=columns,
        detect_parent_accounts=detect_parent_accounts,
        balance_sign=balance_sign if one_balance else None,
        summary_accounts=summary_accounts,
        accept_balance_difference=accept_balance_difference,
    )
    try:
        result = _load(sheet, options)
    except IngestError as exc:
        if exc.candidates and all(ASK_SUMMARY in error for error in exc.errors):
            aside, errors = _outcome(sheet, replace(options, summary_accounts=ALL))
            kept, _ = _outcome(sheet, replace(options, summary_accounts=frozenset()))
            if not (aside.adds_up or kept.adds_up):  # no answer makes it a trial balance
                return _with(reading, errors=errors)
            return _with(
                reading,
                questions=(SUMMARY_ROWS,),
                detail=max(aside.detail, kept.detail, reading.detail),
                summary=SummaryQuestion(exc.candidates, aside, kept),
            )
        return _with(reading, errors=exc.errors)
    read = _read(result)
    return _with(
        reading,
        proven=True,
        accounts=read.accounts,
        summary_accounts=read.summary_accounts,
        totals_checked=read.totals_checked,
        detail=read.detail,
        total_debit=read.total_debit,
        total_credit=read.total_credit,
        balance_agrees=any(BALANCE_AGREES in note.message for note in result.notes),
    )


BALANCE_AGREES = "(a balance) agrees with debit minus credit"


def _load(sheet: RawSheet, options: IngestOptions) -> IngestResult:
    day = date(2000, 1, 1)
    return load_sheet(sheet, entity="reading", period_start=day, period_end=day, options=options)


def _read(result: IngestResult) -> Outcome:
    notes = [note.message for note in result.notes]
    rows = result.trial_balance.rows
    one_currency = len({row.currency for row in rows}) == 1
    return Outcome(
        adds_up=True,
        accounts=len(rows),
        total_debit=sum((row.debit for row in rows), Decimal(0)) if one_currency else None,
        total_credit=sum((row.credit for row in rows), Decimal(0)) if one_currency else None,
        totals_checked=any(m.startswith(TOTALS_NOTES) for m in notes),
        summary_accounts=sum(m.startswith("parent account") for m in notes),
        detail=max(len(row.account_code) for row in rows),
    )


def _outcome(sheet: RawSheet, options: IngestOptions) -> tuple[Outcome, tuple[str, ...]]:
    """What the worksheet imports to with these options, and why not when it does not."""
    try:
        return _read(_load(sheet, options)), ()
    except IngestError as exc:
        return Outcome(adds_up=False), exc.errors


def _with(reading: Reading, **changes: object) -> Reading:
    return replace(reading, **changes)  # type: ignore[arg-type]


def read_by_content(  # noqa: PLR0913 (the worksheet and how to read the amounts)
    sheet: RawSheet,
    *,
    number_format: NumberFormat = ENGLISH,
    currency: str | None = None,
    detect_parent_accounts: bool = True,
    summary_accounts: SummaryAnswer = None,
    column_currency: str | None = None,
) -> Reading:
    """What ``sheet`` is read as, and whether that was proven. ``currency`` is the one the
    engagement already has, used when the titles name none; ``column_currency`` the one a
    currency column must hold (the import's rule), None to read it as it stands. Never
    raises."""
    if sheet.too_large is not None or not sheet.has_data:
        return Reading()
    grid = _Grid(sheet.rows, number_format)
    reading = _by_titles(sheet, grid) or _by_content(grid)
    return prove(
        sheet,
        reading,
        number_format=number_format,
        currency=currency,
        detect_parent_accounts=detect_parent_accounts,
        summary_accounts=summary_accounts,
        column_currency=column_currency,
    )
