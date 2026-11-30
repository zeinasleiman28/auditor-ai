"""The period on the "check the file before importing" screen (ADR 0015).

The period is read from the file (``ingest/period.py``) and shown already filled in; the
accountant confirms it with the worksheet and the columns, or types it. This module holds
the two server sides of that:

* ``sheet_periods``: for each worksheet of the file being looked at, the period to show and
  one line saying where it came from. An engagement that already has a period (from "Start
  next period") is compared with the file: when they disagree nothing is chosen, both are
  named, and the accountant picks one. That is how the wrong year's file is noticed before
  it is imported.
* ``period_for_import``: the period the import is given, read again from what was typed and
  checked again. The page's own reading of the two fields is a convenience; this is the
  authority.

``typed_date`` reads one typed date. The page reads the same forms the same way; one table
(``tests/typed_dates.json``) drives the tests of both.

Nothing here logs. The messages quote dates only, never anything from the file.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from auditor_ai.domain.money import Currency
from auditor_ai.ingest.period import FIRST_YEAR, PeriodSource, read_period, resolve
from auditor_ai.ingest.preview import FilePreview
from auditor_ai.ingest.reader import RawSheet
from auditor_ai.web.engagements import EngagementRefusedError, OpenEngagement, check_period

Period = tuple[date, date]

FOUND: Final = {
    PeriodSource.HEADING: "Found in the file's heading",
    PeriodSource.SHEET: "Taken from the worksheet name",
    PeriodSource.FILE: "Taken from the file name",
}
NOT_FOUND: Final = "Not found in the file. Type the year."
ENGAGEMENT_PERIOD: Final = "The period of this engagement."
NO_PERIOD: Final = (
    "The period is not set yet. Type it on the screen that checks the file, then import."
)

_DIGITS: Final = re.compile(r"(\d{2})(\d{2})(\d{4}|\d{2})")
_SEPARATED: Final = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})")
_YEAR_FIRST: Final = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_YEAR: Final = re.compile(r"\d{4}")


def expected_period(engagement: OpenEngagement) -> Period | None:
    """The period the engagement already has, if it has one."""
    if engagement.period_start is None or engagement.period_end is None:
        return None
    return engagement.period_start, engagement.period_end


def today() -> date:
    """Today on this computer's clock."""
    return datetime.now().astimezone().date()


def bad_date(which: Literal["start", "end"], now: date) -> str:
    example = "01/01/2022" if which == "start" else "31/12/2022"
    return (
        f"The {which} of the period is not a date the program can use. Type the day, the "
        f"month and the year, for example {example}, with a year from {FIRST_YEAR} to "
        f"{now.year + 1}."
    )


def typed_date(text: str, now: date, *, year_is: Literal["start", "end"]) -> date | None:
    """One date as the accountant typed it, or None when it is not one. Read day first:
    ``31122022``, ``311222``, ``31/12/2022``, ``31-12-22``, ``31.12.2022``; also
    ``2022-12-31``. A year alone is its first day (``year_is="start"``) or its last. Two
    digits of year are this century unless that is after next year. Only a year from 1990
    to next year is a date here."""
    typed = text.strip()
    if _YEAR.fullmatch(typed):
        year, month, day = int(typed), *((1, 1) if year_is == "start" else (12, 31))
    elif match := _YEAR_FIRST.fullmatch(typed):
        year, month, day = int(match[1]), int(match[2]), int(match[3])
    elif match := _DIGITS.fullmatch(typed) or _SEPARATED.fullmatch(typed):
        year, month, day = int(match[3]), int(match[2]), int(match[1])
        if len(match[3]) == 2:  # noqa: PLR2004 (two digits of year)
            year = 2000 + year if 2000 + year <= now.year + 1 else 1900 + year
    else:
        return None
    if not FIRST_YEAR <= year <= now.year + 1:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


class PeriodChoice(BaseModel):
    """One of the two periods the accountant picks between when they disagree."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: str
    end: str


class PeriodOut(BaseModel):
    """The period the import screen opens with for one worksheet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: str | None
    end: str | None
    """ISO dates; both None when the accountant must type the period or pick one."""
    note: str
    """Where the period came from, or why there is none, in words for the accountant."""
    choices: tuple[PeriodChoice, ...] = ()
    """The engagement's period, then the file's, when the two disagree."""


class PeriodRules(BaseModel):
    """What the page needs to read a typed period the way the server will."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    signed_ends: tuple[str, ...]
    """The period ends already signed for this client, oldest first: never imported again."""
    first_year: int
    last_year: int


class PreviewOut(FilePreview):
    """What the file holds, and for each worksheet the period to show (same order)."""

    periods: tuple[PeriodOut, ...]
    period_rules: PeriodRules


def _shown(period: Period, note: str) -> PeriodOut:
    return PeriodOut(start=period[0].isoformat(), end=period[1].isoformat(), note=note)


def propose(  # noqa: PLR0913 (what one worksheet says and what the client has)
    heading: Sequence[Sequence[object]],
    sheet_name: str,
    file_name: str,
    *,
    expected: Period | None,
    signed_ends: Sequence[date],
    now: date,
) -> PeriodOut:
    """The period to show for one worksheet. ``expected`` is the period the engagement
    already has: it is the period, and the file is not read for one (ADR 0018). Only an
    engagement left without a period by an earlier version has it read from the file."""
    if expected is not None:
        return _shown(expected, ENGAGEMENT_PERIOD)
    found = read_period(heading, sheet_name, file_name, today=now)
    if found is None:
        return PeriodOut(start=None, end=None, note=NOT_FOUND)
    return _shown(resolve(found, signed_ends), FOUND[found.source])


def sheet_periods(  # noqa: PLR0913 (one screen's worth of facts, each named)
    raw: Sequence[RawSheet],
    preview: FilePreview,
    file_name: str,
    *,
    expected: Period | None,
    signed_ends: Sequence[date],
    now: date,
) -> PreviewOut:
    """``preview`` with each worksheet's period. The heading of a worksheet is the rows
    above its column titles: the row confirmed at this client's last import of the same
    layout, or else the row recognised; a worksheet with neither has no heading to read."""
    periods = []
    for sheet, described in zip(raw, preview.sheets, strict=True):
        kept = described.remembered
        titles = kept.header_row if kept is not None else described.header_row
        heading = [row.cells for row in sheet.rows if titles is not None and row.number < titles]
        periods.append(
            propose(
                heading,
                described.name,
                file_name,
                expected=expected,
                signed_ends=signed_ends,
                now=now,
            )
        )
    rules = PeriodRules(
        signed_ends=tuple(day.isoformat() for day in signed_ends),
        first_year=FIRST_YEAR,
        last_year=now.year + 1,
    )
    return PreviewOut(**preview.model_dump(), periods=tuple(periods), period_rules=rules)


NO_CURRENCY: Final = (
    "The currency is not set yet. Type it on the screen that checks the file, then import."
)
BAD_CURRENCY: Final = (
    "This currency is not one the program knows. Type its three-letter code, for example "
    "LBP or USD."
)
_currency: TypeAdapter[str] = TypeAdapter(Currency)


def currency_for_import(
    confirmed: str | None, *, expected: str | None, from_column: bool
) -> str | None:
    """The currency of the import: the one confirmed on the screen, checked here; else the
    engagement's. None only when the file's currency column gives each row its own.
    ``EngagementRefusedError`` carries the sentence to show."""
    if confirmed is not None and confirmed.strip():
        try:
            return _currency.validate_python(confirmed.strip().upper())
        except ValidationError as exc:
            raise EngagementRefusedError("invalid currency", BAD_CURRENCY) from exc
    if expected is not None or from_column:
        return expected
    raise EngagementRefusedError("the currency is not set", NO_CURRENCY)


def period_for_import(
    typed_from: str | None,
    typed_to: str | None,
    *,
    expected: Period | None,
    signed_ends: Sequence[date],
    now: date,
) -> Period:
    """The period of the import: what was typed on the screen, read and checked here, or
    the engagement's own when the request names none. ``EngagementRefusedError`` carries the
    sentence to show when it cannot be used."""
    if typed_from is None and typed_to is None:
        if expected is None:
            raise EngagementRefusedError("the period is not set", NO_PERIOD)
        start, end = expected
    else:
        first = typed_date(typed_from or "", now, year_is="start")
        last = typed_date(typed_to or "", now, year_is="end")
        if first is None:
            raise EngagementRefusedError("the period start is not a date", bad_date("start", now))
        if last is None:
            raise EngagementRefusedError("the period end is not a date", bad_date("end", now))
        start, end = first, last
    check_period(start, end, signed_ends)
    return start, end
