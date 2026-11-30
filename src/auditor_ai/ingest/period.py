"""The period a trial balance file says it is for, read by plain code (no model).

Three places are looked at, in this order: the rows above the column titles of the chosen
worksheet (text such as "As at 31 December 2022", and cells holding a real date), the
worksheet's name, and the file's name. ``read_period`` gives the period start, the period
end and the place that gave them, or None. ``resolve`` then fills in a start the file did not
give.

Nothing is proposed when the places disagree, when one place holds two different end dates,
or when the year is before 1990 or after next year. The sign-off and "Same as last period"
are keyed on the period end and a signed period is never overwritten, so a wrong guess would
stay with the client; asking the accountant costs four keystrokes.

The texts are client data: nothing here logs, and no message quotes them.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Final

FIRST_YEAR: Final = 1990
HEADING_ROWS: Final = 30
"""How many rows above the column titles are read: a heading is never longer."""


class PeriodSource(StrEnum):
    HEADING = "heading"
    SHEET = "sheet"
    FILE = "file"


@dataclass(frozen=True)
class FoundPeriod:
    """What one place said. Either ``end`` is a date (with ``start`` when the place gave
    both), or only ``year`` is known."""

    start: date | None
    end: date | None
    year: int
    source: PeriodSource


_MONTH_NAMES: Final = {
    1: ("january", "jan", "janvier", "janv"),
    2: ("february", "feb", "fevrier", "fevr", "fev"),
    3: ("march", "mar", "mars"),
    4: ("april", "apr", "avril", "avr"),
    5: ("may", "mai"),
    6: ("june", "jun", "juin"),
    7: ("july", "jul", "juillet", "juil"),
    8: ("august", "aug", "aout"),
    9: ("september", "sept", "sep", "septembre"),
    10: ("october", "oct", "octobre"),
    11: ("november", "nov", "novembre"),
    12: ("december", "dec", "decembre"),
}
_MONTHS: Final = {name: number for number, names in _MONTH_NAMES.items() for name in names}
_M: Final = "|".join(sorted(_MONTHS, key=len, reverse=True))
_BEFORE: Final = r"(?<!\d)(?<!\d[/.\-])"
_AFTER: Final = r"(?!\d)(?![/.\-]\d)"
_ISO: Final = re.compile(rf"{_BEFORE}(\d{{4}})([/.\-])(\d{{1,2}})\2(\d{{1,2}}){_AFTER}")
_NUMERIC: Final = re.compile(rf"{_BEFORE}(\d{{1,2}})([/.\-])(\d{{1,2}})\2(\d{{4}}|\d{{2}}){_AFTER}")
_DAY_MONTH: Final = re.compile(
    rf"(?<![\w])(\d{{1,2}})(?:st|nd|rd|th|er)?\s+(?:of\s+)?({_M})\b\.?,?\s+(\d{{4}}|\d{{2}})(?!\d)"
)
_MONTH_DAY: Final = re.compile(
    rf"(?<![a-z])({_M})\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)"
)
_JOINED: Final = re.compile(
    rf"(?<![^\W_])(\d{{1,2}})[\s\-./]?({_M})[\s\-./]?(\d{{4}}|\d{{2}})(?!\d)"
)
"""A day, a month name and a year written together or with one mark: 31DEC18, 31-Dec-18."""
_MONTH_YEAR: Final = re.compile(rf"(?<![a-z])({_M})\b\.?\s+(\d{{4}})(?!\d)")
_YEAR: Final = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_RANGE_WORDS: Final = frozenset(
    {"to", "au", "-", chr(0x2013), chr(0x2014), "until", "till", "through", "thru", "a", "jusqu'au"}
)
_START_WORD: Final = re.compile(r"(?:from|depuis|debut|start|starting|beginning)\W*$")
_PRINTED: Final = re.compile(
    r"\b(?:printed|print date|run date|generated|exported|imprime|edite|"
    r"date d'edition|date d'impression)\b"
)
"""A row that says when the report was printed: its date is not the period."""


def _fold(text: str) -> str:
    """Lower case, no accents, no time of day, one kind of space."""
    plain = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch)).casefold()
    plain = plain.replace("_", " ").replace(chr(0x2019), "'")
    return re.sub(r"\s+", " ", re.sub(r"\b\d{2}:\d{2}(:\d{2})?\b", " ", plain)).strip()


def _year(text: str, today: date) -> int:
    """A year as written; two digits are this century unless that is after next year."""
    if len(text) == 4:  # noqa: PLR2004 (a year in full)
        return int(text)
    year = 2000 + int(text)
    return year if year <= today.year + 1 else year - 100


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _month_end(year: int, month: int) -> date | None:
    first = _date(year + month // 12, month % 12 + 1, 1)
    return first - timedelta(days=1) if first is not None else None


@dataclass(frozen=True)
class _Token:
    at: int
    until: int
    day: date


def _tokens(text: str, today: date) -> tuple[list[_Token], set[int]]:
    """Every full date in ``text`` with its place, and every year standing alone. A date
    written with digits is read day first; month first only when day first is not a date."""
    found: list[_Token] = []

    def take(pattern: re.Pattern[str], read: Callable[[re.Match[str]], date | None]) -> None:
        nonlocal text
        for match in list(pattern.finditer(text)):
            day = read(match)
            if day is None:
                continue
            found.append(_Token(match.start(), match.end(), day))
            text = text[: match.start()] + " " * (match.end() - match.start()) + text[match.end() :]

    take(_ISO, lambda m: _date(int(m[1]), int(m[3]), int(m[4])))
    take(
        _NUMERIC,
        lambda m: (
            _date(_year(m[4], today), int(m[3]), int(m[1]))
            or _date(_year(m[4], today), int(m[1]), int(m[3]))
        ),
    )
    take(_DAY_MONTH, lambda m: _date(_year(m[3], today), _MONTHS[m[2]], int(m[1])))
    take(_JOINED, lambda m: _date(_year(m[3], today), _MONTHS[m[2]], int(m[1])))
    take(_MONTH_DAY, lambda m: _date(int(m[3]), _MONTHS[m[1]], int(m[2])))
    take(_MONTH_YEAR, lambda m: _month_end(int(m[2]), _MONTHS[m[1]]))
    years = {int(m[1]) for m in _YEAR.finditer(text)}
    return sorted(found, key=lambda t: t.at), years


class _UnclearError(Exception):
    """A place says two things, or names a year no trial balance can be for."""


@dataclass(frozen=True)
class _Said:
    start: date | None
    end: date | None
    year: int


def _sort_dates(text: str, tokens: Sequence[_Token], starts: set[date], ends: set[date]) -> None:
    """Put each date of one text with the starts or with the ends."""
    skip = False
    for i, token in enumerate(tokens):
        if skip:
            skip = False
            continue
        after = tokens[i + 1] if i + 1 < len(tokens) else None
        between = text[token.until : after.at].strip() if after is not None else ""
        if after is not None and between in _RANGE_WORDS and token.day < after.day:
            starts.add(token.day)
            ends.add(after.day)
            skip = True
        elif _START_WORD.search(text[: token.at]):
            starts.add(token.day)
        else:
            ends.add(token.day)


def _said(texts: Iterable[str], today: date) -> _Said | None:
    """What one place says: None when it names no date and no year; ``_UnclearError`` when it
    cannot be read one way only."""
    starts: set[date] = set()
    ends: set[date] = set()
    years: set[int] = set()
    for raw in texts:
        text = _fold(raw)
        if not text or _PRINTED.search(text):
            continue
        tokens, alone = _tokens(text, today)
        years |= alone
        _sort_dates(text, tokens, starts, ends)
    if len(ends) > 1 or len(starts) > 1 or (starts and not ends):
        raise _UnclearError
    if not ends and len(years) > 1:
        raise _UnclearError
    if ends and years - {day.year for day in ends | starts}:
        # "2022-22aug23": a year standing beside a date of another year. Which of the two
        # is the period cannot be told, so nothing is proposed (ADR 0018).
        raise _UnclearError
    if not ends and not years:
        return None
    end = next(iter(ends), None)
    start = next(iter(starts), None)
    year = end.year if end is not None else next(iter(years))
    if not FIRST_YEAR <= year <= today.year + 1:
        raise _UnclearError
    if start is not None and (end is None or start >= end or start.year < FIRST_YEAR):
        raise _UnclearError
    return _Said(start=start, end=end, year=year)


def _row_text(cells: Sequence[object]) -> str:
    """One row as one text; a cell holding a real date is written year first."""
    parts = []
    for cell in cells:
        if isinstance(cell, datetime):
            parts.append(cell.date().isoformat())
        elif isinstance(cell, date):
            parts.append(cell.isoformat())
        elif cell is not None and not isinstance(cell, bool):
            parts.append(str(cell))
    return " ".join(parts)


def _stem(file_name: str) -> str:
    """The file's name without its folder and its extension."""
    name = file_name.replace("\\", "/").rpartition("/")[2]
    stem, dot, _ = name.rpartition(".")
    return stem if dot else name


def read_period(
    heading: Sequence[Sequence[object]],
    sheet_name: str,
    file_name: str,
    *,
    today: date,
) -> FoundPeriod | None:
    """The period the file says it is for, or None when it does not say or does not say it
    one way only. ``heading`` is the rows above the column titles, as the reader gave them."""
    places = (
        (PeriodSource.HEADING, [_row_text(row) for row in heading[:HEADING_ROWS]]),
        (PeriodSource.SHEET, [sheet_name]),
        (PeriodSource.FILE, [_stem(file_name)]),
    )
    try:
        said = [(source, _said(texts, today)) for source, texts in places]
    except _UnclearError:
        return None
    found = [(source, what) for source, what in said if what is not None]
    if not found or len({what.year for _, what in found}) > 1:
        return None
    dated = [(source, what) for source, what in found if what.end is not None]
    if len({what.end for _, what in dated}) > 1:
        return None
    source, what = dated[0] if dated else found[0]
    return FoundPeriod(start=what.start, end=what.end, year=what.year, source=source)


def year_after(start: date) -> date:
    """The last day of the year that starts on ``start``."""
    try:
        again = start.replace(year=start.year + 1)
    except ValueError:  # 29 February has no same date next year
        again = start.replace(year=start.year + 1, day=28) + timedelta(days=1)
    return again - timedelta(days=1)


def default_start(end: date, signed_ends: Sequence[date]) -> date:
    """The start of a period of which only the end is known: the day after the client's last
    signed period before it, when that gives a period of one year or less; otherwise
    1 January of the end's year."""
    earlier = [signed for signed in signed_ends if signed < end]
    if earlier:
        start = max(earlier) + timedelta(days=1)
        if start < end <= year_after(start):
            return start
    return date(end.year, 1, 1)


def resolve(found: FoundPeriod, signed_ends: Sequence[date]) -> tuple[date, date]:
    """The whole period: a year alone is 1 January to 31 December; an end alone gets
    ``default_start``."""
    if found.end is None:
        return date(found.year, 1, 1), date(found.year, 12, 31)
    return found.start or default_start(found.end, signed_ends), found.end
