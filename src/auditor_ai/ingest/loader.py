"""Load a trial balance file into a validated ``TrialBalance``.

Every problem is reported with its Excel row number, all at once rather than
stopping at the first. Every conversion, skipped row, hidden row or column and
formula result used is recorded as a note for the reviewer. Notes contain
amounts and account names, so they are returned, never logged.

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
* The currency comes from a currency column or the ``currency`` option. If
  both are present, every row must agree with the option.

Error messages (``IngestError``, printed on the operator's stderr) name the row,
the column and the kind of problem, never an account code, a name or an amount.
Notes carry values: they are the reviewer's report, printed with it.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, ValidationError

from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.domain.money import minor_unit
from auditor_ai.domain.text import ALLOWED_FORMAT_CHARS, BIDI_CONTROLS, char_label
from auditor_ai.ingest.amounts import ENGLISH, AmountError, NumberFormat, parse_amount
from auditor_ai.ingest.headers import HeaderError, HeaderMap, find_header, normalize_header
from auditor_ai.ingest.reader import (
    CSV_DELIMITERS,
    RawRow,
    RawSheet,
    ReadError,
    check_file,
    decode_csv,
    read_csv,
    read_excel,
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


class IngestError(ValueError):
    """The file cannot become a trial balance. ``errors`` lists every problem found."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        shown = "\n".join(self.errors[:MAX_REPORTED_ERRORS])
        more = len(self.errors) - MAX_REPORTED_ERRORS
        suffix = f"\n... and {more} more" if more > 0 else ""
        super().__init__(
            f"{len(self.errors)} problem(s) in the trial balance file:\n{shown}{suffix}"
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
    """Excel only: the sheet to read; required if several sheets hold data."""
    header: HeaderMap | None = None
    """An explicitly confirmed source row and column mapping."""
    detect_parent_accounts: bool = True
    """Treat a code that starts other codes (5 for 512) as a summary of them."""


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

    def note(self, row: int | None, message: str) -> None:
        self.notes.append(IngestNote(row=row, message=message))

    def cell(self, raw: RawRow, name: str) -> object:
        column = self.header.columns.get(name)
        if column is None or column >= len(raw.cells):
            return None
        return raw.cells[column]


# --- Reading and finding the header -------------------------------------------


def _read_csv_with_header(path: Path, encoding: str) -> tuple[RawSheet, HeaderMap, str]:
    """Try each allowed delimiter; exactly one must yield a header row."""
    text = decode_csv(path, encoding)
    found: list[tuple[RawSheet, HeaderMap, str]] = []
    problems: list[Exception] = []
    for delimiter in CSV_DELIMITERS:
        try:
            sheet = read_csv(text, delimiter)
            found.append((sheet, find_header([r.cells for r in sheet.rows]), delimiter))
        except (ReadError, HeaderError) as exc:
            problems.append(exc)
    if len(found) == 1:
        return found[0]
    if found:
        names = ", ".join(DELIMITER_NAMES[d] for _, _, d in found)
        raise ReadError(f"a header row is found with more than one delimiter ({names})")
    ambiguous = [p for p in problems if "ambiguous" in str(p)]
    if ambiguous:
        raise ambiguous[0]
    raise HeaderError(
        "no header row found with a comma, semicolon or tab delimiter: need columns for "
        "account code, account name, debit and credit (English, French or Arabic headers)"
    )


def _read(path: Path, options: IngestOptions) -> tuple[RawSheet, HeaderMap, list[IngestNote]]:
    notes: list[IngestNote] = []
    if check_file(path) == ".csv":
        sheet, header, delimiter = _read_csv_with_header(path, options.encoding)
        notes.append(IngestNote(row=None, message=f"CSV delimiter: {DELIMITER_NAMES[delimiter]}"))
    else:
        sheet = read_excel(path, options.sheet)
        if path.suffix.lower() == ".xls":
            notes.append(
                IngestNote(
                    row=None,
                    message="Legacy Excel values are read as saved. "
                    "Recalculate formula workbooks in Excel before import.",
                )
            )
        if options.header is None:
            header = find_header([r.cells for r in sheet.rows])
        else:
            header = options.header
        if header.row_index >= len(sheet.rows) or any(
            col >= len(sheet.rows[header.row_index].cells) for col in header.columns.values()
        ):
            raise HeaderError("The selected header row or columns do not exist on this sheet.")
        notes += [
            IngestNote(
                row=None, message=f"column {get_column_letter(c + 1)} is hidden in the workbook"
            )
            for c in sheet.hidden_columns
        ]
    if header.ll_account_tree:
        if options.currency and options.currency != "LBP":
            raise HeaderError(
                "DB Bal LL and CR Bal LL contain LBP amounts. Select LBP or leave currency blank."
            )
        notes.append(
            IngestNote(
                row=None,
                message=(
                    "LL account tree: imported closing balances in LBP at up to three "
                    "decimal places. "
                    "Rows marked * are rollups. Blank Cur identifies posting rows."
                ),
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
    return sheet, header, notes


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
    if state.header.ll_account_tree:
        if _is_blank(value):
            return "LBP"
        raise _CellError("unexpected Cur value in the LL account tree")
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
    try:
        amount, notes = parse_amount(
            value, number_format=state.options.number_format, minor_unit=places
        )
    except AmountError as exc:
        raise _CellError(f"{label}: {exc}") from exc
    for message in notes:
        state.note(row, f"{label}: {message}")
    return amount


def _columns_note(columns: Sequence[int], header: HeaderMap) -> list[str]:
    used = set(header.columns.values())
    return [get_column_letter(c + 1) for c in columns if c in used]


# --- Rows -----------------------------------------------------------------------


def _is_totals_row(state: _State, raw: RawRow) -> bool:
    code, name = state.cell(raw, "code"), state.cell(raw, "name")
    if normalize_header(code) in TOTAL_WORDS:
        return True
    return _is_blank(code) and normalize_header(name) in TOTAL_WORDS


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


def _parse_row(state: _State, raw: RawRow) -> None:
    n = raw.number
    problems = _formula_checks(state, raw)
    parsed: dict[str, object] = {}
    for name, reader in (("account_code", _account_code), ("account_name", _account_name)):
        source = "code" if name == "account_code" else "name"
        try:
            parsed[name] = reader(state.cell(raw, source), state, n)
        except _CellError as exc:
            problems.append(str(exc))
    try:
        currency = _currency(state.cell(raw, "currency"), state, n)
        places = 3 if state.header.ll_account_tree else minor_unit(currency)
        debit = _amount(state.cell(raw, "debit"), "debit", places, state, n)
        credit = _amount(state.cell(raw, "credit"), "credit", places, state, n)
        parsed["debit"], parsed["credit"] = _signed_columns(debit, credit, state, n)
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


def _parents(rows: Sequence[TrialBalanceRow]) -> dict[tuple[str, str], list[TrialBalanceRow]]:
    """Each parent account's sub-accounts, keyed by (code, currency).

    Sorted by code, the codes starting with "5" sit right after "5" itself.
    """
    parents: dict[tuple[str, str], list[TrialBalanceRow]] = {}
    for currency in {row.currency for row in rows}:
        ordered = sorted((r for r in rows if r.currency == currency), key=lambda r: r.account_code)
        for i, row in enumerate(ordered):
            j = i + 1
            while j < len(ordered) and ordered[j].account_code.startswith(row.account_code):
                j += 1
            if j > i + 1:
                parents[(row.account_code, currency)] = ordered[i + 1 : j]
    return parents


def _check_parent(state: _State, parent: TrialBalanceRow, leaves: list[TrialBalanceRow]) -> None:
    n = state.first_seen[(parent.account_code, parent.currency)]
    code = parent.account_code
    if parent.debit == 0 and parent.credit == 0:
        state.note(n, f"parent account {code} skipped: a heading with no balance")
        return
    net = parent.debit - parent.credit
    total = sum((leaf.debit - leaf.credit for leaf in leaves), Decimal(0))
    if net == total:
        message = f"it equals the sum of its {len(leaves)} sub-account(s)"
        state.note(n, f"parent account {code} skipped: {message}")
        return
    state.errors.append(
        f"row {n}: a parent account with {len(leaves)} sub-account(s) whose net balance "
        "differs from their sum; is it a summary row that does not add up, or a posting "
        "account? If the chart has posting accounts with sub-accounts, set "
        "detect_parent_accounts=False"
    )


def _skip_parent_accounts(state: _State) -> None:
    """Check each parent against its sub-accounts that are not parents themselves, then drop it."""
    if not state.options.detect_parent_accounts:
        state.note(None, "parent-account detection is off: every code is read as an account")
        return
    parents = _parents(state.rows)
    for row in state.rows:
        subs = parents.get((row.account_code, row.currency))
        if subs is not None:
            leaves = [r for r in subs if (r.account_code, r.currency) not in parents]
            _check_parent(state, row, leaves)
    state.rows = [r for r in state.rows if (r.account_code, r.currency) not in parents]


def _check_totals(state: _State) -> None:
    if not state.totals:
        return
    if len(state.totals) > 1:
        rows = ", ".join(str(t.row) for t in state.totals)
        state.errors.append(
            f"more than one totals row (rows {rows}); which one to check is unclear"
        )
        return
    totals = state.totals[0]
    currencies = {row.currency for row in state.rows}
    if len(currencies) != 1:
        state.errors.append(
            f"row {totals.row}: a totals row cannot be checked in a file with "
            f"{len(currencies)} currencies"
        )
        return
    places = 3 if state.header.ll_account_tree else minor_unit(next(iter(currencies)))
    try:
        debit = _amount(totals.debit, "totals debit", places, state, totals.row)
        credit = _amount(totals.credit, "totals credit", places, state, totals.row)
    except _CellError as exc:
        state.errors.append(f"row {totals.row}: {exc}")
        return
    sum_debit = sum((r.debit for r in state.rows), Decimal(0))
    sum_credit = sum((r.credit for r in state.rows), Decimal(0))
    if state.header.ll_account_tree:
        if debit - credit != sum_debit - sum_credit:
            state.errors.append(f"row {totals.row}: Root net balance differs from posting rows")
        elif (debit, credit) != (sum_debit, sum_credit):
            state.note(
                totals.row,
                (
                    f"Root gross balances ({debit} debit / {credit} credit) differ from "
                    "posting rows "
                    f"({sum_debit} debit / {sum_credit} credit). The net balances match. "
                    "The statements use the posting rows."
                ),
            )
        return
    if (debit, credit) != (sum_debit, sum_credit):
        state.errors.append(
            f"row {totals.row}: totals row does not equal the sum of the account rows "
            "(truncated export?)"
        )
        return
    state.note(totals.row, "totals row skipped; it matches the sum of the account rows")


def _parse_rows(state: _State, rows: Sequence[RawRow]) -> None:
    for raw in rows:
        if all(_is_blank(cell) for cell in raw.cells) and not _columns_note(
            raw.uncached_formula_columns, state.header
        ):
            state.blank_rows.append(raw.number)
        elif state.header.ll_account_tree and state.cell(raw, "currency") == "*":
            state.note(raw.number, "rollup row marked * was excluded")
        elif _is_totals_row(state, raw) or (
            state.header.ll_account_tree
            and normalize_header(state.cell(raw, "code")) == "root"
            and _is_blank(state.cell(raw, "name"))
        ):
            state.errors.extend(f"row {raw.number}: {p}" for p in _formula_checks(state, raw))
            state.totals.append(
                _Totals(raw.number, state.cell(raw, "debit"), state.cell(raw, "credit"))
            )
        elif _subtotal_label(state, raw) is not None:
            state.errors.append(
                f"row {raw.number}: looks like a subtotal row; subtotal rows are not "
                "supported yet: export without them or remove them"
            )
        else:
            _parse_row(state, raw)
    if state.blank_rows:
        state.note(None, f"blank rows skipped: {', '.join(map(str, state.blank_rows))}")
    if not state.rows and not state.errors:
        state.errors.append("no account rows found below the header")
    if state.rows:
        if not state.header.ll_account_tree:
            _skip_parent_accounts(state)
        _check_totals(state)
    if not state.errors:
        _check_balanced(state)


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
        sheet, header, notes = _read(Path(path), opts)
    except (ReadError, HeaderError) as exc:
        raise IngestError([str(exc)]) from exc
    state = _State(header=header, options=opts, notes=notes)
    _parse_rows(state, sheet.rows[header.row_index + 1 :])
    if state.errors:
        raise IngestError(state.errors)
    try:
        tb = TrialBalance(
            entity=entity, period_start=period_start, period_end=period_end, rows=tuple(state.rows)
        )
    except ValidationError as exc:
        raise IngestError([e["msg"] for e in exc.errors()]) from exc
    return IngestResult(trial_balance=tb, notes=tuple(state.notes))
