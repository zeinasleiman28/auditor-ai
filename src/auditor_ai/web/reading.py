"""What the import screen says was read from the file, and was proven (plan of 29 Nov, step 1).

For each worksheet: the columns read by ``ingest/content.py`` (or the columns this client
confirmed at its last import of the same layout, proven again), whether the figures add up,
and the currency. For the file: which worksheet is read. The screen states each of these in
one line with "Change", and asks only what could not be proven.

* **The worksheet.** The one whose reading is proven. With two, the one with the most
  detailed account codes, and the other is named. Two equally detailed: the accountant
  chooses.
* **The currency.** Named in the titles of the columns read; else read from a currency
  column; else the engagement's; else offered from this client's last signed period, as a
  question; else asked. The titles never lose to a default: a file titled in LL is never
  read as USD. A title that names another currency than the engagement's is asked, naming
  both.

The sentences quote worksheet names, column letters, row numbers and currency codes, never
an amount, a code or an account name. Nothing here logs.
"""

from collections.abc import Mapping, Sequence

from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict

from auditor_ai.domain.money import MINOR_UNITS
from auditor_ai.ingest.amounts import NumberFormat
from auditor_ai.ingest.content import Reading, prove, read_by_content
from auditor_ai.ingest.preview import FilePreview
from auditor_ai.ingest.reader import RawSheet
from auditor_ai.review import ReleaseStore, ReleaseStoreError
from auditor_ai.web.period import PreviewOut
from auditor_ai.web.wording import plain_problems

CURRENCY_FROM_TITLES = "Named in the column titles"
CURRENCY_FROM_COLUMN = "Read from the currency column, row by row"
CURRENCY_OF_ENGAGEMENT = "The currency of this engagement"
CURRENCY_NOT_FOUND = "The file does not say its currency. Type it, for example LBP or USD."
CURRENCY_LAST_PERIOD = (
    "The file does not say its currency. This client's last signed period was in {code}. Check it."
)
SAME_LAYOUT = "Read the same way as this client's last import, and the figures add up."


class ReadingOut(BaseModel):
    """One worksheet as the screen states it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    header_row: int | None
    columns: dict[str, int] | None
    balance_sign: str | None = None
    """Only for this client's remembered layout with one balance column."""
    proven: bool
    remembered: bool = False
    accounts: int = 0
    summary_accounts: int = 0
    totals_checked: bool = False
    detail: int = 0
    notes: tuple[str, ...] = ()
    """What the reviewer should know about the reading, in one sentence each."""
    questions: tuple[str, ...] = ()
    """What could not be decided, or did not add up, in one sentence each."""


class CurrencyOut(BaseModel):
    """The currency the screen opens with for one worksheet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str | None
    """The code to use; None when the accountant must type or pick it."""
    note: str
    ask: bool
    """True when the field is shown open: the value (if any) is an offer, not a finding."""
    from_column: bool = False
    choices: tuple[str, ...] = ()
    """The engagement's currency and the file's, when the two disagree."""


class SheetChoiceOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | None
    """The worksheet read; None when the accountant must choose (or nothing could be read)."""
    note: str = ""


class ImportPreviewOut(PreviewOut):
    """What the file holds; for each worksheet (same order) its period, what it was read as
    and its currency; and the worksheet read."""

    readings: tuple[ReadingOut, ...]
    currencies: tuple[CurrencyOut, ...]
    chosen: SheetChoiceOut
    known_currencies: tuple[str, ...]
    """The codes the program can import, for the page to check a typed currency."""


def _letters(columns: Mapping[str, int], *fields: str) -> str:
    return " and ".join(get_column_letter(columns[f] + 1) for f in fields)


def _notes(reading: Reading) -> tuple[str, ...]:
    notes = []
    columns = reading.columns or {}
    if reading.same_as is not None:
        other = {"debit": reading.same_as[0], "credit": reading.same_as[1]}
        read = _letters(columns, "debit", "credit")
        notes.append(
            f"Columns {_letters(other, 'debit', 'credit')} give the same balance on every "
            f"row as {read}; {read} are read."
        )
    if reading.inferred_credit is not None:
        notes.append(
            f"Column {get_column_letter(reading.inferred_credit + 1)} has no title; it is read "
            f"as the credit beside the debit in column {_letters(columns, 'debit')}."
        )
    return tuple(notes)


def reading_out(reading: Reading, sheet: str | None, *, remembered: bool = False) -> ReadingOut:
    problems = plain_problems(reading.errors, sheet)
    notes = (*reading.notes, *_notes(reading))
    if remembered and reading.proven:
        notes = (SAME_LAYOUT, *notes)
    return ReadingOut(
        header_row=reading.header_row,
        columns=dict(reading.columns) if reading.columns is not None else None,
        proven=reading.proven,
        remembered=remembered and reading.proven,
        accounts=reading.accounts,
        summary_accounts=reading.summary_accounts,
        totals_checked=reading.totals_checked,
        detail=reading.detail,
        notes=notes,
        questions=(*reading.questions, *problems),
    )


def _read_one(
    sheet: RawSheet,
    described_remembered: object,
    *,
    number_format: NumberFormat,
    currency: str | None,
    detect_parent_accounts: bool,
) -> tuple[Reading, bool]:
    """The client's remembered layout when the figures prove it again; else the reading by
    content. The bool says which."""
    kept = described_remembered
    if kept is not None:
        columns = dict(getattr(kept, "columns", {}))
        sign = getattr(kept, "balance_sign", None)
        again = prove(
            sheet,
            Reading(header_row=getattr(kept, "header_row", None), columns=columns),
            number_format=number_format,
            currency=currency,
            balance_sign=sign,
            detect_parent_accounts=detect_parent_accounts,
        )
        if again.proven:
            return again, True
    found = read_by_content(
        sheet,
        number_format=number_format,
        currency=currency,
        detect_parent_accounts=detect_parent_accounts,
    )
    return found, False


def chosen_sheet(preview: FilePreview, readings: Sequence[ReadingOut]) -> SheetChoiceOut:
    """The worksheet read: the one proven, or the most detailed of several. Without any
    proven, the rule of the preview (ADR 0012) stands."""
    if not preview.workbook:
        return SheetChoiceOut(name=preview.suggested)
    proven = [(s, r) for s, r in zip(preview.sheets, readings, strict=True) if r.proven]
    if not proven:
        return SheetChoiceOut(name=preview.suggested)
    most = max(r.detail for _, r in proven)
    best = [s for s, r in proven if r.detail == most]
    others = [s.label for s, r in proven if r.detail < most]
    if len(best) > 1:
        names = ", ".join(f'"{s.label}"' for s in best)
        return SheetChoiceOut(
            name=None,
            note=f"The worksheets {names} each hold a trial balance that adds up. Choose the "
            "one to import.",
        )
    note = ""
    if len(others) == 1:
        note = (
            f'The worksheet "{others[0]}" also adds up, with fewer account levels; it is not read.'
        )
    elif others:
        listed = ", ".join(f'"{name}"' for name in others)
        note = f"The worksheets {listed} also add up, with fewer account levels; they are not read."
    return SheetChoiceOut(name=best[0].name, note=note)


def currency_out(
    named: str | None,
    *,
    from_column: bool,
    expected: str | None,
    last_period: str | None,
) -> CurrencyOut:
    """The currency for one worksheet (see the module's rules)."""
    if from_column:
        return CurrencyOut(value=None, note=CURRENCY_FROM_COLUMN, ask=False, from_column=True)
    if named is not None and named in MINOR_UNITS:
        if expected is None or expected == named:
            return CurrencyOut(value=named, note=CURRENCY_FROM_TITLES, ask=False)
        return CurrencyOut(
            value=None,
            note=f"This engagement is in {expected}, but the column titles say {named}. "
            "Choose the currency of this file.",
            ask=True,
            choices=(expected, named),
        )
    if expected is not None:
        return CurrencyOut(value=expected, note=CURRENCY_OF_ENGAGEMENT, ask=False)
    if last_period is not None:
        return CurrencyOut(
            value=last_period, note=CURRENCY_LAST_PERIOD.format(code=last_period), ask=True
        )
    return CurrencyOut(value=None, note=CURRENCY_NOT_FOUND, ask=True)


def read_sheets(  # noqa: PLR0913 (the file, how to read it, and what the client has)
    raw: Sequence[RawSheet],
    preview: FilePreview,
    *,
    number_format: NumberFormat,
    detect_parent_accounts: bool,
    expected_currency: str | None,
    last_currency: str | None,
) -> tuple[tuple[ReadingOut, ...], tuple[CurrencyOut, ...], SheetChoiceOut]:
    """Each worksheet's reading and currency, and the worksheet read."""
    readings: list[ReadingOut] = []
    currencies: list[CurrencyOut] = []
    for sheet, described in zip(raw, preview.sheets, strict=True):
        reading, kept = _read_one(
            sheet,
            described.remembered,
            number_format=number_format,
            currency=expected_currency or last_currency,
            detect_parent_accounts=detect_parent_accounts,
        )
        readings.append(reading_out(reading, sheet.name or None, remembered=kept))
        columns = reading.columns or {}
        currencies.append(
            currency_out(
                reading.currency,
                from_column="currency" in columns,
                expected=expected_currency,
                last_period=last_currency,
            )
        )
    return tuple(readings), tuple(currencies), chosen_sheet(preview, readings)


def latest_currency(releases: ReleaseStore, client_id: str) -> str | None:
    """The currency of the client's last signed period; None for a new client, or when its
    statements cannot be read (nothing is offered then)."""
    periods = releases.periods(client_id)
    if not periods:
        return None
    try:
        return releases.load(client_id, periods[-1]).statements.currency
    except ReleaseStoreError:
        return None
