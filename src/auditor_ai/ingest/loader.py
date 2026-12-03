"""Load a trial balance file into a validated ``TrialBalance``.

Every problem is reported with its Excel row number, all at once rather than
stopping at the first. Every conversion, skipped row, hidden row or column and
formula result used is recorded as a note for the reviewer. Notes contain
amounts and account names, so they are returned, never logged.

Which worksheet (workbooks only):

* A named sheet is read. With no name, the only sheet holding data is read. With
  several, the one sheet with a recognisable header row is read, whatever its
  position, and a note lists the sheets that were not read. Two candidates, or
  none, is an error that names them: a sheet is never chosen between equals.
* A hidden worksheet that is read gets a note saying so.

Which columns:

* By default the header row is found by its titles (``headers.find_header``).
* ``IngestOptions.columns`` with ``header_row`` is the reviewer's own choice of
  columns (the import screen); it is validated and recorded as a note.
* Amounts come from a debit and a credit column, or from one signed balance
  column. The second needs ``balance_sign`` (is a positive amount a debit or a
  credit?): it is never guessed, and the balanced check then validates it.

Row handling:

* Rows above the header and blank rows are skipped, with a note.
* A parent account (its code is the start of other codes in the same
  currency, as 5 is for 512) is skipped, but only after checking that its
  net balance equals the sum of its sub-accounts, or that it has no balance
  (a heading). Otherwise it is an error: reading both would count every
  amount twice and the TB would still balance. ``detect_parent_accounts``
  turns this off for charts whose posting accounts have sub-accounts.
* A totals row is skipped, but only after checking that its figures equal
  the sum of the account rows; a mismatch (a truncated export?) is an error.
  A row with amounts and neither a code nor a name is a totals row with no
  label, and is checked the same way. A row with a code, amounts and no name
  is the totals row when its amounts equal the sum of the accounts (some
  exports put a count or a level in the code column); otherwise it is an
  account with its name missing.
* A column of amounts is never the currency: found by its title, it is not
  read as the currency, with a note; chosen by the reviewer, it is refused.
* A subtotal row ("Total classe 5", "Sous-total", "مجموع الصنف 5") is an
  error for now: its label sits where the code goes, so it would otherwise be
  read as an account.
* Account codes Excel stored as numbers (``4011.0``) become ``"4011"``, with
  a note. Leading zeros Excel already dropped cannot be recovered, and a code
  stored as a whole number (``4011``) gets no note; see docs/open-questions.md.
* Bidi override and isolate characters are removed from names, with a note.
* Invisible characters that never belong in a name (zero-width space, word
  joiner, zero-width no-break space, soft hyphen) are removed from names, with
  a note. Any other Unicode format character, except the marks Arabic needs
  (ZWNJ, ZWJ, LRM, RLM, ALM), is a row error.
  Over-long names are rejected, never truncated.
* A negative debit is moved to the credit column (and vice versa), with a note.
* An account row with no amount at all is read as zero; one note lists such rows.
* The currency comes from a currency column or the ``currency`` option. If
  both are present, every row must agree with the option.

Error messages (``IngestError``, printed on the operator's stderr) name the row,
the column and the kind of problem, never an account code, a name or an amount.
``IngestError.sheet`` names the worksheet the rows are in.
Notes carry values: they are the reviewer's report, printed with it.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, ValidationError

from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.domain.money import minor_unit
from auditor_ai.domain.text import ALLOWED_FORMAT_CHARS, BIDI_CONTROLS, char_label
from auditor_ai.ingest.amounts import ENGLISH, AmountError, NumberFormat, parse_amount
from auditor_ai.ingest.headers import (
    BALANCE_FIELD,
    CODE_AND_NAME,
    FIELD_LABELS,
    FIELDS,
    HeaderError,
    HeaderMap,
    find_header,
    layout_problem,
    normalize_header,
)
from auditor_ai.ingest.layout import layout_key
from auditor_ai.ingest.reader import (
    CSV_DELIMITERS,
    XLS_SUFFIX,
    RawRow,
    RawSheet,
    ReadError,
    check_file,
    decode_csv,
    pick_sheet,
    read_csv,
    read_excel_sheets,
    read_xls_sheets,
    sheets_with_data,
)
from auditor_ai.ingest.validate import (
    ASK_SUMMARY,
    BALANCE_DIFFERS,
    Candidate,
    SummaryAnswer,
    balance_column,
    differs,
    not_candidates,
    set_aside,
    summary_candidates,
)

MAX_REPORTED_ERRORS = 50
TOTAL_WORDS = frozenset(
    {"total", "totals", "grand total", "total général", "total general", "المجموع", "الإجمالي"}
)
SUBTOTAL_WORDS = frozenset(
    {
        "total",
        "totals",
        "subtotal",
        "sub-total",
        "sous-total",
        "مجموع",
        "المجموع",
        "إجمالي",
        "الإجمالي",
    }
)
"""First words of a subtotal label, already normalised (e.g. "total classe 5")."""
DELIMITER_NAMES = {",": "comma", ";": "semicolon", "\t": "tab"}
STRIPPED_INVISIBLES = frozenset("\u200b\u2060\ufeff\u00ad")
"""Zero-width space, word joiner, zero-width no-break space, soft hyphen: stripped with a note."""
PLACES_WHEN_UNKNOWN = 6
"""The most decimal places an amount is read with, whatever the currency (ADR 0018)."""
MAX_ROWS_IN_A_NOTE = 20
BalanceSign = Literal["debit_positive", "credit_positive"]
"""In a one-balance-column file: which side a positive amount is on."""
BALANCE_SIGNS: tuple[BalanceSign, ...] = ("debit_positive", "credit_positive")


class IngestNote(BaseModel):
    """Something the reviewer should know: a conversion, a skipped or hidden row, ..."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    row: int | None
    """Excel row number, or None for a note about the whole file."""
    message: str


class IngestResult(BaseModel):
    """A validated trial balance and the notes produced while reading it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    trial_balance: TrialBalance
    notes: tuple[IngestNote, ...]
    layout_key: str | None = None
    """A hash of the rows from the first to the column titles (``layout.layout_key``): what a
    confirmed layout is remembered under for this client's next import."""


class IngestError(ValueError):
    """The file cannot become a trial balance. ``errors`` lists every problem found."""

    def __init__(
        self,
        errors: Sequence[str],
        sheet: str | None = None,
        candidates: Sequence[tuple[int, Candidate]] = (),
    ) -> None:
        self.errors = tuple(errors)
        self.sheet = sheet
        self.candidates = tuple(candidates)
        """The rows that may be summary accounts, each with its row number, when the file
        was refused because nobody has said whether they are (ADR 0019)."""
        """The worksheet the problems are in; None for a CSV file or a problem with the
        whole workbook."""
        shown = "\n".join(self.errors[:MAX_REPORTED_ERRORS])
        more = len(self.errors) - MAX_REPORTED_ERRORS
        suffix = f"\n... and {more} more" if more > 0 else ""
        where = f" (sheet {sheet!r})" if sheet else ""
        super().__init__(
            f"{len(self.errors)} problem(s) in the trial balance file{where}:\n{shown}{suffix}"
        )


@dataclass(frozen=True)
class IngestOptions:
    """How to read one file. Nothing here is ever guessed."""

    currency: str | None = None
    """Currency of every row; required unless the file has a currency column."""
    number_format: NumberFormat = ENGLISH
    encoding: str = "utf-8"
    """CSV only: "utf-8" (default) or "cp1256"."""
    sheet: str | None = None
    """Excel only: the sheet to read; required when which sheet holds the trial balance is
    not clear from the headers."""
    detect_parent_accounts: bool = True
    """Treat a code that starts other codes (5 for 512) as a summary of them."""
    header_row: int | None = None
    """The row of the column titles, as numbered in Excel; given together with ``columns``."""
    columns: Mapping[str, int] | None = None
    """The reviewer's choice of columns: field (``headers.FIELDS``) to 0-based column. With
    it, the titles are not interpreted at all."""
    balance_sign: BalanceSign | None = None
    """Required when amounts come from one balance column, refused otherwise."""
    summary_accounts: SummaryAnswer = None
    """The reviewer's answer about the rows that may be summary accounts (ADR 0019): the
    codes that are, or ``"all"`` of the candidates. None: nobody has answered, and a file
    with such rows is refused, naming them. No account is ever left out without it."""
    accept_balance_difference: bool = False
    """The reviewer chose the debit and credit columns after being told that a balance
    column beside them differs: the difference is then a note, not a refusal."""


class _CellError(ValueError):
    """One problem with one cell; the loader adds the row number."""


@dataclass
class _Totals:
    row: int
    debit: object
    credit: object


@dataclass
class _State:
    header: HeaderMap
    options: IngestOptions
    notes: list[IngestNote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    rows: list[TrialBalanceRow] = field(default_factory=list)
    first_seen: dict[tuple[str, str], int] = field(default_factory=dict)
    totals: list[_Totals] = field(default_factory=list)
    blank_rows: list[int] = field(default_factory=list)
    no_amount_rows: list[int] = field(default_factory=list)
    nameless: list[RawRow] = field(default_factory=list)
    """Rows with a code and amounts but no name: the totals row when they equal the accounts,
    otherwise not counted. Decided once the accounts are summed (``_settle_nameless``)."""
    uncounted: list[int] = field(default_factory=list)
    """Rows with amounts and no name that are not the totals row: named when the trial
    balance does not balance, since one of them may be an account."""
    extra_places: list[int] = field(default_factory=list)
    """Rows holding an amount with more decimal places than the currency uses (ADR 0018)."""
    other_balance: int | None = None
    """A column titled as a balance beside the debit and credit read (ADR 0019)."""
    balance_differs: list[int] = field(default_factory=list)
    """Rows on which that balance is not debit minus credit, in either sign."""
    candidates: list[tuple[int, Candidate]] = field(default_factory=list)
    """Rows that may be summary accounts and that nobody has answered about."""

    def note(self, row: int | None, message: str) -> None:
        self.notes.append(IngestNote(row=row, message=message))

    def cell(self, raw: RawRow, name: str) -> object:
        column = self.header.columns.get(name)
        if column is None or column >= len(raw.cells):
            return None
        return raw.cells[column]


# --- Reading and finding the header -------------------------------------------


def _read_csv_with_header(path: Path, encoding: str) -> tuple[RawSheet, HeaderMap | None, str]:
    """Try each allowed delimiter; exactly one must yield a header row. A delimiter whose
    titles name a field twice (opening and closing "Debit") is a candidate too, as a worksheet
    is: its header is None, and only the reviewer's columns can read it."""
    text = decode_csv(path, encoding)
    found: list[tuple[RawSheet, HeaderMap | None, str]] = []
    problems: list[Exception] = []
    for delimiter in CSV_DELIMITERS:
        try:
            sheet = read_csv(text, delimiter)
            found.append((sheet, find_header([r.cells for r in sheet.rows]), delimiter))
        except HeaderError as exc:
            problems.append(exc)
            if "ambiguous" in str(exc):
                found.append((sheet, None, delimiter))
        except ReadError as exc:
            problems.append(exc)
    if len(found) == 1:
        return found[0]
    if found:
        names = ", ".join(DELIMITER_NAMES[d] for _, _, d in found)
        raise ReadError(f"a header row is found with more than one delimiter ({names})")
    raise HeaderError(
        "no header row found with a comma, semicolon or tab delimiter: need columns for "
        "account code, account name, debit and credit (English, French or Arabic headers)"
    )


def _the_trial_balance_sheet(with_data: Sequence[RawSheet]) -> tuple[RawSheet, HeaderMap | None]:
    """Among several worksheets holding data, the one whose header row is recognised. Two
    such sheets, or none, is an error naming them: the reviewer names the sheet."""
    found: list[tuple[RawSheet, HeaderMap | None]] = []
    for sheet in with_data:
        if sheet.too_large is not None:
            continue
        try:
            found.append((sheet, find_header([r.cells for r in sheet.rows])))
        except HeaderError as exc:
            if "ambiguous" in str(exc):  # its titles are a trial balance's: a candidate
                found.append((sheet, None))
    if len(found) == 1:
        return found[0]
    if found:
        names = ", ".join(sheet.name for sheet, _ in found)
        raise ReadError(
            f"workbook has {len(found)} sheets that look like a trial balance ({names}); "
            "name the sheet to read"
        )
    names = ", ".join(sheet.name for sheet in with_data)
    raise ReadError(
        f"workbook has {len(with_data)} sheets with data ({names}) and none has a header row "
        "with account code, account name, debit and credit; name the sheet to read"
    )


def _sheet_notes(chosen: RawSheet, sheets: Sequence[RawSheet]) -> list[IngestNote]:
    """What the reviewer must know about the choice: the sheets not read, a hidden sheet read."""
    notes = []
    others = [
        f"{s.name!r}"
        + (" (empty)" if not sheets_with_data([s]) else "")
        + (" (hidden)" if s.hidden else "")
        for s in sheets
        if s is not chosen
    ]
    if others:
        message = f"sheet {chosen.name!r} read; sheets not read: {', '.join(others)}"
        notes.append(IngestNote(row=None, message=message))
    if chosen.hidden:
        message = f"sheet {chosen.name!r} is hidden in the workbook"
        notes.append(IngestNote(row=None, message=message))
    return notes


def _open(
    path: Path, options: IngestOptions
) -> tuple[RawSheet, HeaderMap | None, list[IngestNote]]:
    """The rows to read, the header when finding the rows already found it, and the notes."""
    suffix = check_file(path)
    if suffix == ".csv":
        sheet, header, delimiter = _read_csv_with_header(path, options.encoding)
        note = IngestNote(row=None, message=f"CSV delimiter: {DELIMITER_NAMES[delimiter]}")
        return sheet, header, [note]
    sheets = read_xls_sheets(path) if suffix == XLS_SUFFIX else read_excel_sheets(path)
    with_data = sheets_with_data(sheets)
    found: HeaderMap | None = None
    if options.sheet is not None or len(with_data) <= 1:
        sheet = pick_sheet(sheets, options.sheet)
    else:
        sheet, found = _the_trial_balance_sheet(with_data)
    notes = _sheet_notes(sheet, sheets)
    if not sheet.formulas_reported:
        notes.append(
            IngestNote(
                row=None,
                message="old .xls file: formula results cannot be told apart from typed "
                "values, so they are used without a note per cell",
            )
        )
    notes += [
        IngestNote(row=None, message=f"column {get_column_letter(c + 1)} is hidden in the workbook")
        for c in sheet.hidden_columns
    ]
    return sheet, found, notes


def _chosen_header(sheet: RawSheet, options: IngestOptions) -> tuple[HeaderMap, IngestNote]:
    """The reviewer's own columns, checked: every field known, a whole layout, each column
    inside the sheet. The titles are quoted in no message; the note names the columns."""
    columns, row = options.columns, options.header_row
    if columns is None or row is None:
        raise HeaderError("the header row and the columns are chosen together: give both")
    index = next((i for i, r in enumerate(sheet.rows) if r.number == row), None)
    if index is None:
        raise HeaderError(f"header row {row} is not in the file")
    unknown = sorted(set(columns) - set(FIELDS))
    if unknown:
        raise HeaderError(f"unknown column field(s): {', '.join(unknown)}")
    problem = layout_problem(columns)
    if problem is not None:
        raise HeaderError(problem)
    width = max(len(r.cells) for r in sheet.rows)
    outside = [FIELD_LABELS[f] for f in FIELDS if f in columns and not 0 <= columns[f] < width]
    if outside:
        raise HeaderError(f"the column chosen is outside the file for: {', '.join(outside)}")
    chosen = ", ".join(
        f"{FIELD_LABELS[f]} = {get_column_letter(columns[f] + 1)}" for f in FIELDS if f in columns
    )
    note = IngestNote(row=row, message=f"columns chosen by the reviewer: {chosen}")
    return HeaderMap(row_index=index, columns=dict(columns)), note


def _holds_amounts(sheet: RawSheet, header: HeaderMap, column: int) -> bool:
    """Whether the column holds numbers below the titles, and nothing else."""
    cells = [
        r.cells[column]
        for r in sheet.rows[header.row_index + 1 :]
        if column < len(r.cells) and not _is_blank(r.cells[column])
    ]
    if not cells:
        return False
    for cell in cells:
        if isinstance(cell, bool) or (isinstance(cell, str) and cell.strip().isalpha()):
            return False
        try:
            parse_amount(cell, number_format=ENGLISH, minor_unit=PLACES_WHEN_UNKNOWN)
        except AmountError:
            return False
    return True


def _without_an_amount_currency(
    sheet: RawSheet, header: HeaderMap, *, chosen: bool
) -> tuple[HeaderMap, list[IngestNote]]:
    """A column of amounts is never the currency. Found by its title it is set aside, with a
    note; chosen by the reviewer it is refused, in words."""
    column = header.columns.get("currency")
    if column is None or not _holds_amounts(sheet, header, column):
        return header, []
    letter = get_column_letter(column + 1)
    if chosen:
        raise HeaderError(
            f"column {letter} is chosen as the currency, but it holds amounts, not currency codes"
        )
    columns = {f: c for f, c in header.columns.items() if f != "currency"}
    note = IngestNote(
        row=None,
        message=f"column {letter} has a currency title but holds amounts; it is not read as "
        "the currency",
    )
    return HeaderMap(row_index=header.row_index, columns=columns), [note]


def _header(
    sheet: RawSheet, found: HeaderMap | None, options: IngestOptions
) -> tuple[HeaderMap, list[IngestNote]]:
    """The header to read with, and what the reviewer must know about it."""
    notes: list[IngestNote] = []
    if options.columns is not None or options.header_row is not None:
        header, note = _chosen_header(sheet, options)
        notes.append(note)
    else:
        header = found or find_header([r.cells for r in sheet.rows])
    header, currency_notes = _without_an_amount_currency(sheet, header, chosen=bool(notes))
    notes += currency_notes
    one_balance = BALANCE_FIELD in header.columns
    if one_balance and options.balance_sign not in BALANCE_SIGNS:
        raise HeaderError(
            "amounts are in one balance column: say whether a positive amount is a debit or "
            "a credit"
        )
    if not one_balance and options.balance_sign is not None:
        raise HeaderError(
            "a sign for a balance column was given, but the amounts are in debit and credit columns"
        )
    if one_balance:
        letter = get_column_letter(header.columns[BALANCE_FIELD] + 1)
        positive, negative = (
            ("debit", "credit") if options.balance_sign == "debit_positive" else ("credit", "debit")
        )
        notes.append(
            IngestNote(
                row=None,
                message=f"amounts read from one balance column ({letter}): a positive amount "
                f"is a {positive}, a negative amount a {negative}",
            )
        )
    if _one_column(header):
        letter = get_column_letter(header.columns["code"] + 1)
        notes.append(
            IngestNote(
                row=None,
                message=f"account code and name read from one column ({letter}): the code is "
                "the number before the first space, the name the rest",
            )
        )
    header_row = sheet.rows[header.row_index].number
    if header_row > 1:
        notes.append(
            IngestNote(
                row=header_row,
                message=f"header found on row {header_row}; the rows above it were skipped",
            )
        )
    return header, notes


# --- Cells ----------------------------------------------------------------------


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _account_code(value: object, state: _State, row: int) -> str:
    if _is_blank(value):
        raise _CellError("account code is missing")
    if isinstance(value, bool):
        raise _CellError("account code is a boolean, not text or a whole number")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not value.is_integer():
            raise _CellError("account code is a number with a fraction, not a whole number")
        code = str(int(value))
        state.note(row, f"account code read from a number ({value!r} -> {code!r})")
        return code
    if isinstance(value, str):
        return value.strip()
    raise _CellError(f"account code is a {type(value).__name__}, not text or a whole number")


def _account_name(value: object, state: _State, row: int) -> str:
    if _is_blank(value):
        raise _CellError("account name is missing")
    text = value if isinstance(value, str) else str(value)
    if not isinstance(value, str):
        state.note(row, f"account name read from a {type(value).__name__} value")
    removed = sum(ch in BIDI_CONTROLS for ch in text)
    if removed:
        text = "".join(ch for ch in text if ch not in BIDI_CONTROLS)
        state.note(
            row, f"removed {removed} bidirectional override/isolate character(s) from the name"
        )
    invisible = [ch for ch in text if ch in STRIPPED_INVISIBLES]
    if invisible:
        text = "".join(ch for ch in text if ch not in STRIPPED_INVISIBLES)
        labels = ", ".join(sorted({char_label(ch) for ch in invisible}))
        state.note(row, f"removed {len(invisible)} invisible character(s) from the name ({labels})")
    other = sorted(
        {ch for ch in text if unicodedata.category(ch) == "Cf" and ch not in ALLOWED_FORMAT_CHARS}
    )
    if other:
        labels = ", ".join(char_label(ch) for ch in other)
        raise _CellError(
            f"account name contains format character(s) {labels}; only ZWNJ, ZWJ, LRM, RLM and "
            "ALM are allowed"
        )
    return text


def _currency(value: object, state: _State, row: int) -> str:
    option = state.options.currency
    if "currency" not in state.header.columns or _is_blank(value):
        if option is None:
            raise _CellError("currency is missing (no currency column value and no option)")
        return option
    text = str(value).strip()
    code = text.upper()
    if code != text:
        state.note(row, f"currency {text!r} read as {code!r}")
    if option is not None and code != option:
        raise _CellError(f"currency {code} differs from the file's currency option {option}")
    return code


def _amount(value: object, label: str, places: int, state: _State, row: int) -> Decimal:
    """The cell as an amount, kept as the file holds it (ADR 0018): read with the currency's
    decimal places when it has no more, otherwise with the fewest places that hold it, up to
    ``PLACES_WHEN_UNKNOWN``. The row is then listed in one note for the whole file."""
    error: AmountError | None = None
    for allowed in range(places, max(places, PLACES_WHEN_UNKNOWN) + 1):
        try:
            amount, notes = parse_amount(
                value, number_format=state.options.number_format, minor_unit=allowed
            )
        except AmountError as exc:
            error = exc
            continue
        for message in notes:
            state.note(row, f"{label}: {message}")
        if allowed > places and row not in state.extra_places[-1:]:
            state.extra_places.append(row)
        return amount
    raise _CellError(f"{label}: {error}") from error


def _columns_note(columns: Sequence[int], header: HeaderMap) -> list[str]:
    used = set(header.columns.values())
    return [get_column_letter(c + 1) for c in columns if c in used]


# --- Rows -----------------------------------------------------------------------


def _is_totals_row(state: _State, raw: RawRow) -> bool:
    """A row labelled as the totals, or a row with amounts and neither a code nor a name
    (a totals row with no label). Either is only skipped once ``_check_totals`` has found
    it equal to the sum of the account rows."""
    code, name = state.cell(raw, "code"), state.cell(raw, "name")
    if normalize_header(code) in TOTAL_WORDS:
        return True
    if not _is_blank(code):
        return False
    if normalize_header(name) in TOTAL_WORDS:
        return True
    return _is_blank(name) and _only_amounts(state, raw)


def _only_amounts(state: _State, raw: RawRow) -> bool:
    """Whether the row's amount cells hold at least one amount and nothing that is not one.
    A cell that cannot be read as an amount keeps the row an account row, so it is reported
    with its missing code and name, never set aside."""
    cells = [state.cell(raw, f) for f in ("debit", "credit", BALANCE_FIELD)]
    filled = [cell for cell in cells if not _is_blank(cell)]
    try:
        for cell in filled:
            parse_amount(cell, number_format=state.options.number_format, minor_unit=6)
    except AmountError:
        return False
    return bool(filled)


def _subtotal_label(state: _State, raw: RawRow) -> str | None:
    """The row's label if it reads like "Total classe 5": from the code, or the name if no code."""
    code, name = state.cell(raw, "code"), state.cell(raw, "name")
    label = name if _is_blank(code) else code
    words = normalize_header(label).split()
    if len(words) > 1 and words[0] in SUBTOTAL_WORDS:
        return str(label).strip()
    return None


def _formula_checks(state: _State, raw: RawRow) -> list[str]:
    for letter in _columns_note(raw.cached_formula_columns, state.header):
        state.note(raw.number, f"column {letter}: value taken from the formula's cached result")
    return [
        f"column {letter}: formula has no cached value (the file was saved by a program "
        "that does not calculate formulas); open and re-save it in Excel"
        for letter in _columns_note(raw.uncached_formula_columns, state.header)
    ]


def _signed_columns(
    debit: Decimal, credit: Decimal, state: _State, row: int
) -> tuple[Decimal, Decimal]:
    """Move negative amounts to the other column, with a note for each."""
    new_debit = max(debit, Decimal(0)) + max(-credit, Decimal(0))
    new_credit = max(credit, Decimal(0)) + max(-debit, Decimal(0))
    if debit < 0:
        state.note(row, f"negative debit {debit} moved to the credit column as {-debit}")
    if credit < 0:
        state.note(row, f"negative credit {credit} moved to the debit column as {-credit}")
    return new_debit, new_credit


def _from_balance(balance: Decimal, sign: BalanceSign | None) -> tuple[Decimal, Decimal]:
    """One signed balance as (debit, credit): the amount on its side, zero on the other."""
    signed = balance if sign == "debit_positive" else -balance
    zero = Decimal(0)
    return (signed, zero) if signed > 0 else (zero, -signed if signed < 0 else zero)


def _amounts(state: _State, raw: RawRow, places: int) -> tuple[Decimal, Decimal]:
    """The row's (debit, credit), from the two columns or from the one balance column."""
    n = raw.number
    if BALANCE_FIELD in state.header.columns:
        cell = state.cell(raw, BALANCE_FIELD)
        if _is_blank(cell):
            state.no_amount_rows.append(n)
        balance = _amount(cell, "balance", places, state, n)
        return _from_balance(balance, state.options.balance_sign)
    debit_cell, credit_cell = state.cell(raw, "debit"), state.cell(raw, "credit")
    if _is_blank(debit_cell) and _is_blank(credit_cell):
        state.no_amount_rows.append(n)
    debit = _amount(debit_cell, "debit", places, state, n)
    credit = _amount(credit_cell, "credit", places, state, n)
    return _signed_columns(debit, credit, state, n)


def _one_column(header: HeaderMap) -> bool:
    """The code and the name are chosen in the same column: each cell holds both."""
    return "code" in header.columns and header.columns.get("name") == header.columns["code"]


def _code_and_name_cells(state: _State, raw: RawRow) -> tuple[object, object]:
    """The row's code and name cells; split from one cell when they share a column."""
    code, name = state.cell(raw, "code"), state.cell(raw, "name")
    if not _one_column(state.header) or _is_blank(code):
        return code, name
    match = CODE_AND_NAME.match(code) if isinstance(code, str) else None
    if match is None:
        raise _CellError(
            "the account code and name are read from one column, but this cell does not "
            "start with a code followed by a name"
        )
    return match.group(1), match.group(2)


def _parse_row(state: _State, raw: RawRow) -> None:
    n = raw.number
    problems = _formula_checks(state, raw)
    parsed: dict[str, object] = {}
    try:
        cells = dict(zip(("code", "name"), _code_and_name_cells(state, raw), strict=True))
    except _CellError as exc:
        problems.append(str(exc))
        cells = {}
    for name, reader in (("account_code", _account_code), ("account_name", _account_name)):
        source = "code" if name == "account_code" else "name"
        if not cells:
            break
        try:
            parsed[name] = reader(cells[source], state, n)
        except _CellError as exc:
            problems.append(str(exc))
    try:
        currency = _currency(state.cell(raw, "currency"), state, n)
        places = minor_unit(currency)
        parsed["debit"], parsed["credit"] = _amounts(state, raw, places)
        parsed["currency"] = currency
    except ValueError as exc:  # _CellError, or an unsupported currency
        problems.append(str(exc))
    if raw.hidden:
        state.note(n, f"row {n} is hidden in the workbook")
    if problems:
        state.errors += [f"row {n}: {p}" for p in problems]
        return
    try:
        row = TrialBalanceRow.model_validate(parsed)
    except ValidationError as exc:
        state.errors += [f"row {n}: {e['loc'][0]}: {e['msg']}" for e in exc.errors()]
        return
    key = (row.account_code, row.currency)
    if key in state.first_seen:
        state.errors.append(
            f"row {n}: duplicate account code in {row.currency} "
            f"(first on row {state.first_seen[key]})"
        )
        return
    state.first_seen[key] = n
    state.rows.append(row)
    _compare_balance(state, raw, row)


def _compare_balance(state: _State, raw: RawRow, row: TrialBalanceRow) -> None:
    """Keep the row when the balance column beside the debit and credit differs from them."""
    column = state.other_balance
    if column is None:
        return
    cell = raw.cells[column] if column < len(raw.cells) else None
    try:
        balance, _ = parse_amount(
            cell, number_format=state.options.number_format, minor_unit=PLACES_WHEN_UNKNOWN
        )
    except AmountError:
        return
    if differs(row.debit, row.credit, balance):
        state.balance_differs.append(raw.number)


def _settle_summary_accounts(state: _State) -> None:
    """The rows that may be summary accounts (ADR 0019). A code that starts other codes, or
    equals them once its trailing zeros are removed, is a candidate and no more: it is left
    out only when the reviewer said it is a summary row. With no answer the file is refused,
    naming each candidate; an account is never left out, or counted beside its accounts,
    without that being said."""
    options = state.options
    if not options.detect_parent_accounts:
        state.note(None, "parent-account detection is off: every code is read as an account")
        return
    candidates = summary_candidates(state.rows)
    if not candidates:
        return
    rows_of = [(state.first_seen[(c.code, c.currency)], c) for c in candidates]
    if options.summary_accounts is None:
        state.candidates = rows_of
        state.errors += [f"row {n}: {ASK_SUMMARY}" for n, _ in rows_of]
        return
    unknown = not_candidates(candidates, options.summary_accounts)
    if unknown:
        state.errors.append(
            f"the answer about summary accounts names {unknown} code(s) that are not "
            "candidates: no other account is ever left out"
        )
        return
    aside = set_aside(candidates, options.summary_accounts)
    for n, c in rows_of:
        if (c.code, c.currency) not in aside:
            said = (
                f"account {c.code} read as an account although {c.under} code(s) are under "
                "it: the reviewer said it is not a summary account"
            )
        elif c.heading:
            said = f"parent account {c.code} skipped: a heading with no balance"
        elif c.equals:
            said = (
                f"parent account {c.code} skipped: it equals the sum of its "
                f"{c.under} sub-account(s)"
            )
        else:
            said = (
                f"parent account {c.code} skipped: it does not equal the sum of its "
                f"{c.under} sub-account(s)"
            )
        state.note(n, said)
    if aside:
        state.note(None, f"{len(aside)} summary account(s) left out as the reviewer confirmed")
    state.rows = [r for r in state.rows if (r.account_code, r.currency) not in aside]


def _say_balance_column(state: _State) -> None:
    """What the balance column beside the debit and credit showed (ADR 0019, decision 2)."""
    if state.other_balance is None:
        return
    letter = get_column_letter(state.other_balance + 1)
    if not state.balance_differs:
        state.note(
            None,
            f"column {letter} (a balance) agrees with debit minus credit on every account row",
        )
    elif state.options.accept_balance_difference:
        state.note(
            None,
            f"column {letter} (a balance) differs from debit minus credit on "
            f"{len(state.balance_differs)} row(s); the columns the reviewer chose are read",
        )
    else:
        said = BALANCE_DIFFERS.format(letter=letter)
        state.errors += [f"row {n}: {said}" for n in state.balance_differs]


def _say_both_sides(state: _State) -> None:
    """A closing balance sits on one side (ADR 0019, decision 3): a note, never a refusal."""
    rows = [
        state.first_seen[(r.account_code, r.currency)] for r in state.rows if r.debit and r.credit
    ]
    if not rows:
        return
    shown = ", ".join(map(str, rows[:MAX_ROWS_IN_A_NOTE]))
    more = len(rows) - MAX_ROWS_IN_A_NOTE
    state.note(
        None,
        f"{len(rows)} account(s) have an amount in both the debit and the credit column: the "
        f"columns may hold the period's movement, not the closing balance: rows {shown}"
        + (f" and {more} more" if more > 0 else ""),
    )


def _check_totals(state: _State) -> None:
    """A totals row is never an account. One that equals the accounts says so in its note;
    one that does not, or cannot be compared, is not counted and its note says that
    (ADR 0018: only debits that do not equal credits refuse a file)."""
    expected = _account_sums(state)
    for totals in state.totals:
        if expected is None:
            said = "totals row not counted: it cannot be checked in a file with several currencies"
        elif _figures(state, totals) == expected:
            said = "totals row skipped; it matches the sum of the account rows"
        else:
            said = "totals row not counted: it does not equal the sum of the account rows"
        state.note(totals.row, said)


def _totals(state: _State, raw: RawRow) -> _Totals:
    """The totals row's figures. In a one-balance-column file there is one: the net of the
    account rows, kept in the debit slot and compared with that net by ``_check_totals``."""
    if BALANCE_FIELD in state.header.columns:
        return _Totals(raw.number, state.cell(raw, BALANCE_FIELD), None)
    return _Totals(raw.number, state.cell(raw, "debit"), state.cell(raw, "credit"))


def _parse_rows(state: _State, rows: Sequence[RawRow]) -> None:
    for raw in rows:
        if all(_is_blank(cell) for cell in raw.cells):
            state.blank_rows.append(raw.number)
        elif _is_totals_row(state, raw):
            state.totals.append(_totals(state, raw))
        elif _subtotal_label(state, raw) is not None:
            state.note(raw.number, "subtotal row not counted")
        elif _is_blank(state.cell(raw, "name")) and _only_amounts(state, raw):
            state.nameless.append(raw)
        else:
            _parse_row(state, raw)
    if state.blank_rows:
        state.note(None, f"blank rows skipped: {', '.join(map(str, state.blank_rows))}")
    if state.no_amount_rows:
        rows_listed = ", ".join(map(str, state.no_amount_rows))
        state.note(None, f"rows with no amount, read as zero: {rows_listed}")
    if not state.rows and not state.errors:
        state.errors.append("no account rows found below the header")
    if state.extra_places:
        shown = ", ".join(map(str, state.extra_places[:MAX_ROWS_IN_A_NOTE]))
        more = len(state.extra_places) - MAX_ROWS_IN_A_NOTE
        state.note(
            None,
            f"{len(state.extra_places)} row(s) hold an amount with more decimal places than "
            f"the currency uses; the amounts are kept as the file holds them: rows {shown}"
            + (f" and {more} more" if more > 0 else ""),
        )
    if state.rows:
        _settle_summary_accounts(state)
        _say_balance_column(state)
        _say_both_sides(state)
        _check_totals(state)
    _settle_nameless(state)
    if not state.errors:
        _check_balanced(state)


def _settle_nameless(state: _State) -> None:
    """Each row with a code, amounts and no name: the totals row when its amounts equal the
    sum of the accounts read; otherwise not counted, with a note. If it was an account, the
    debits no longer equal the credits and ``_check_balanced`` names the row."""
    expected = _account_sums(state)
    for raw in state.nameless:
        if expected is not None and _figures(state, _totals(state, raw)) == expected:
            state.note(
                raw.number,
                "no account name, and its amounts equal the sum of the accounts: read as the "
                "totals row and skipped",
            )
            continue
        state.uncounted.append(raw.number)
        state.note(raw.number, "amounts and no account name: not counted")


def _account_sums(state: _State) -> tuple[Decimal, Decimal] | None:
    """What a totals row must hold: the sums of the debits and the credits of the accounts
    read (in a one-balance-column file, their net in the file's sign, and zero); None when
    there is nothing to compare (no account, or several currencies)."""
    if len({row.currency for row in state.rows}) != 1:
        return None
    sum_debit = sum((r.debit for r in state.rows), Decimal(0))
    sum_credit = sum((r.credit for r in state.rows), Decimal(0))
    if BALANCE_FIELD in state.header.columns:
        net = sum_debit - sum_credit
        return (net if state.options.balance_sign == "debit_positive" else -net, Decimal(0))
    return sum_debit, sum_credit


def _figures(state: _State, totals: _Totals) -> tuple[Decimal, Decimal] | None:
    """A totals row's figures as amounts; None when one cannot be read."""
    places = PLACES_WHEN_UNKNOWN
    try:
        return (
            parse_amount(
                totals.debit, number_format=state.options.number_format, minor_unit=places
            )[0],
            parse_amount(
                totals.credit, number_format=state.options.number_format, minor_unit=places
            )[0],
        )
    except AmountError:
        return None


def _check_balanced(state: _State) -> None:
    """The ``TrialBalance`` invariant, checked here so the message names the currency only
    (the model's own message would echo the totals). Only once every row was read: a row
    that failed is missing from the sum, so its imbalance would be noise."""
    debits: dict[str, Decimal] = {}
    credits: dict[str, Decimal] = {}
    for row in state.rows:
        debits[row.currency] = debits.get(row.currency, Decimal(0)) + row.debit
        credits[row.currency] = credits.get(row.currency, Decimal(0)) + row.credit
    for currency in sorted(debits):
        if debits[currency] != credits[currency]:
            state.errors.append(
                f"trial balance does not balance: {currency} (debits and credits differ)"
            )
    if state.errors:
        state.errors += [
            f"row {n}: amounts and no account name, so the row was not counted"
            for n in state.uncounted
        ]


# --- Entry point ------------------------------------------------------------------


def load_trial_balance(
    path: Path | str,
    *,
    entity: str,
    period_start: date,
    period_end: date,
    options: IngestOptions | None = None,
) -> IngestResult:
    """Read a CSV or Excel trial balance. Raises ``IngestError`` listing every problem."""
    opts = options or IngestOptions()
    try:
        sheet, found, notes = _open(Path(path), opts)
    except (ReadError, HeaderError) as exc:
        raise IngestError([str(exc)]) from exc
    return load_sheet(
        sheet,
        entity=entity,
        period_start=period_start,
        period_end=period_end,
        options=opts,
        found=found,
        notes=notes,
    )


def load_sheet(  # noqa: PLR0913 (one worksheet, its engagement details and how to read it)
    sheet: RawSheet,
    *,
    entity: str,
    period_start: date,
    period_end: date,
    options: IngestOptions,
    found: HeaderMap | None = None,
    notes: Sequence[IngestNote] = (),
) -> IngestResult:
    """One worksheet, already read by the safe reader, as a validated trial balance: every
    check of ``load_trial_balance`` from the header on. This is also how a reading of the
    columns is proven before the accountant sees it (``content.read_by_content``)."""
    opts = options
    notes = list(notes)
    name = sheet.name or None
    try:
        header, header_notes = _header(sheet, found, opts)
    except HeaderError as exc:
        raise IngestError([str(exc)], sheet=name) from exc
    state = _State(header=header, options=opts, notes=notes + header_notes)
    state.other_balance = balance_column(sheet.rows[header.row_index].cells, header.columns)
    _parse_rows(state, sheet.rows[header.row_index + 1 :])
    if state.errors:
        raise IngestError(state.errors, sheet=name, candidates=state.candidates)
    try:
        tb = TrialBalance(
            entity=entity, period_start=period_start, period_end=period_end, rows=tuple(state.rows)
        )
    except ValidationError as exc:
        raise IngestError([e["msg"] for e in exc.errors()]) from exc
    key = layout_key([r.cells for r in sheet.rows], header.row_index)
    return IngestResult(trial_balance=tb, notes=tuple(state.notes), layout_key=key)
