"""The open engagement: created once on Home, before any file is imported (ADR 0013).

An engagement is one client and one period. It is created from the "New engagement" dialog
and written to one small file under the private data folder::

    <private_data_dir>/open-engagement.json

so it is still open after the program is closed and started again, with or without a trial
balance. The trial balance is imported inside it; the review of that trial balance keeps its
own file (``review-in-progress.json``, unchanged), which an earlier version of the program
wrote without this one: such a review still opens, and its engagement is read from the review
itself (``from_review``).

The name typed under "Prepared by" is remembered on this computer in a second small file
(``prepared-by.txt``, the name only) and filled in the next time.

Both files hold client data or a person's name: they live only under the gitignored private
folder, nothing here logs, and every message is a sentence for the accountant that echoes
only what the accountant typed or what Home already shows.
"""

import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain.money import Currency
from auditor_ai.domain.text import Label
from auditor_ai.mapping.saved import ClientId
from auditor_ai.review import ReleaseStore, ReleaseStoreError
from auditor_ai.review.progress import SavedReview

FORMAT_VERSION: Final = 1
FILE_NAME = "open-engagement.json"
PREPARER_FILE = "prepared-by.txt"
CLIENT_CODE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
"""The form a stored client code keeps (the same rule as the saved mappings)."""
_label: TypeAdapter[str] = TypeAdapter(Label)

BAD_CODE = (
    "The client code can hold lowercase letters, digits, hyphens and underscores only, must "
    "start with a letter or a digit, and can be 64 characters at most."
)
BAD_PERIOD = "The period must start before it ends. Check the two dates."
HALF_PERIOD = "Something is missing or wrong in the details you entered. Check them and try again."
BAD_CURRENCY = (
    "This currency is not one the program knows. Enter its three-letter code, for example "
    "USD or LBP."
)
UNKNOWN_CLIENT = (
    "This client is no longer among the clients on this computer. Reload the page and "
    "choose the client again."
)


class EngagementFileError(ValueError):
    """The file of the open engagement is missing or cannot be read."""


class EngagementRefusedError(ValueError):
    """An engagement that cannot be created as entered: ``message`` says why, in a sentence
    for the accountant, and ``detail`` is the short constant the tests know."""

    def __init__(self, detail: str, message: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.message = message


class OpenEngagement(BaseModel):
    """One client, as the accountant entered it once, and its period. The period comes from
    the trial balance and is confirmed at the import (ADR 0015): until then it is not set,
    unless the engagement was started as the client's next period, which is then the period
    the file is expected to be for. A file written by the version that asked for the period
    in the dialog holds one and still opens."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format_version: Literal[1] = FORMAT_VERSION
    client_id: ClientId
    entity: Label
    period_start: date | None = None
    period_end: date | None = None
    currency: Currency | None = None
    """Like the period, read from the trial balance and confirmed at the import (plan of
    29 Nov, step 1); a file written by an earlier version holds one."""
    prepared_by: Label

    @classmethod
    def from_review(cls, saved: SavedReview, currency: str | None = None) -> "OpenEngagement":
        """The engagement of a review in progress, read from the review itself: what an
        in-progress file of the earlier version holds. ``currency`` is the one entered for
        the engagement when that is known; otherwise the trial balance's own (the first in
        alphabetical order when it has several)."""
        tb = saved.tb
        return cls(
            client_id=saved.client_id,
            entity=tb.entity,
            period_start=tb.period_start,
            period_end=tb.period_end,
            currency=currency or min(row.currency for row in tb.rows),
            prepared_by=saved.reviewer,
        )

    def same_engagement(self, other: "OpenEngagement") -> bool:
        """Whether both are the same client and period. An engagement whose period is not
        set yet is the same as any of its client's."""
        if self.client_id != other.client_id:
            return False
        if self.period_end is None or other.period_end is None:
            return True
        return (self.period_start, self.period_end) == (other.period_start, other.period_end)


class NewEngagementIn(BaseModel):
    """What the "New engagement" dialog sends."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    known_client: Annotated[str, Field(max_length=64)] | None = None
    """The code of a client signed off before, as chosen from the list; None for a new one."""
    client_code: Annotated[str, Field(max_length=200)] = ""
    """The code typed for a new client; ignored for a known one, whose code never changes."""
    entity: Label
    period_start: date | None = None
    period_end: date | None = None
    """The dialog sends no period: it is read from the trial balance at the import. One sent
    here, both dates together, is checked and becomes the period the file is expected to be
    for."""
    next_period: bool = False
    """ "Start next period": the period expected is the one after the client's last signed
    period, worked out here."""
    currency: Annotated[str, Field(min_length=1, max_length=8)] | None = None
    """The dialog sends none: the currency comes from the file. One sent is checked."""
    prepared_by: Label


def next_period(last_end: date) -> tuple[date, date]:
    """The period that follows a signed one: from the day after it ended to one year later
    (the day before the same date a year on, so a period ending at a month end still does)."""
    start = last_end + timedelta(days=1)
    try:
        a_year_on = start.replace(year=start.year + 1)
    except ValueError:  # 29 February has no same date next year
        a_year_on = start.replace(year=start.year + 1, day=28) + timedelta(days=1)
    return start, a_year_on - timedelta(days=1)


def period_start_for(end: date, signed_ends: Sequence[date]) -> date:
    """The start of a period of which only the year end was typed (ADR 0018): the day after
    the client's last signed period before it when that makes a year or less; otherwise one
    year before the end, plus a day."""
    earlier = [signed for signed in signed_ends if signed < end]
    if earlier and end <= next_period(max(earlier))[1]:
        return max(earlier) + timedelta(days=1)
    try:
        a_year_back = end.replace(year=end.year - 1)
    except ValueError:  # 29 February has no same date the year before
        a_year_back = end.replace(year=end.year - 1, day=28)
    return a_year_back + timedelta(days=1)


def long_date(day: date) -> str:
    """``2025-12-31`` as "31 December 2025", the way the page writes dates."""
    return f"{day.day} {day:%B} {day.year}"


def _same_name(one: str, other: str) -> bool:
    return " ".join(one.split()).casefold() == " ".join(other.split()).casefold()


def _name_of(releases: ReleaseStore, client_id: str) -> str:
    """The name on the client's latest signed statements; empty when they cannot be read."""
    for period in reversed(releases.periods(client_id)):
        try:
            return releases.load(client_id, period).statements.entity
        except ReleaseStoreError:
            continue
    return ""


def _client_of(body: NewEngagementIn, releases: ReleaseStore | None) -> str:
    """The stored code of the engagement's client. A known client keeps its code whatever
    was typed. A new client's code is lowercased first, must keep the stored form, and must
    not belong to a client with another name: a code retyped for another client would hand
    that client's choices of last period to this one."""
    known = releases.clients() if releases is not None else []
    if body.known_client is not None:
        if body.known_client not in known:
            raise EngagementRefusedError("unknown client", UNKNOWN_CLIENT)
        return body.known_client
    code = body.client_code.strip().lower()
    if not CLIENT_CODE.fullmatch(code):
        raise EngagementRefusedError("invalid client code", BAD_CODE)
    if releases is not None and code in known:
        name = _name_of(releases, code)
        if not _same_name(name, body.entity):
            owner = name or "a client whose saved files cannot be read"
            raise EngagementRefusedError(
                "the client code belongs to another client",
                f'The code "{code}" already belongs to {owner}. Choose that client from the '
                "list, or use another code.",
            )
    return code


def check_period(start: date, end: date, signed_ends: Sequence[date]) -> None:
    """The two rules of a period: it starts before it ends, and its end is not already
    signed for the client (refused here, not at the sign-off after the whole review).
    ``EngagementRefusedError`` carries the sentence to show."""
    if start >= end:
        raise EngagementRefusedError("the period does not start before it ends", BAD_PERIOD)
    if end in signed_ends:
        raise EngagementRefusedError(
            "the period is already signed off",
            f"The period ending {long_date(end)} is already signed off for this "
            "client. Open it from Home to read it, or choose another period.",
        )


def new_engagement(body: NewEngagementIn, releases: ReleaseStore | None) -> OpenEngagement:
    """The engagement the dialog asks for, once every rule holds; otherwise
    ``EngagementRefusedError`` with the sentence to show. Nothing is written here."""
    client_id = _client_of(body, releases)
    signed = releases.periods(client_id) if releases is not None else []
    start, end = body.period_start, body.period_end
    if body.next_period and signed and body.known_client is not None:
        start, end = next_period(signed[-1])
    if start is None and end is not None:  # the year end alone, as the dialog sends it
        start = period_start_for(end, signed)
    if (start is None) != (end is None):
        raise EngagementRefusedError("invalid form: period_start, period_end", HALF_PERIOD)
    if start is not None and end is not None:
        check_period(start, end, signed)
    try:
        return OpenEngagement(
            client_id=client_id,
            entity=body.entity,
            period_start=start,
            period_end=end,
            currency=body.currency.strip().upper() if body.currency is not None else None,
            prepared_by=body.prepared_by,
        )
    except ValidationError as exc:  # only the currency can still be wrong here
        raise EngagementRefusedError("invalid currency", BAD_CURRENCY) from exc


def _write_atomic(path: Path, text: str) -> None:
    """Write beside the final name, flush to the disk, then move into place in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class EngagementStore:
    """The one file of the open engagement, and the remembered "Prepared by" name."""

    folder: Path

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "EngagementStore":
        return cls(folder=(settings or get_settings()).private_data_dir)

    @property
    def path(self) -> Path:
        return self.folder / FILE_NAME

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, engagement: OpenEngagement) -> None:
        _write_atomic(self.path, engagement.model_dump_json(indent=1) + "\n")

    def load(self) -> OpenEngagement:
        """The open engagement, validated as a whole, or ``EngagementFileError``."""
        try:
            return OpenEngagement.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # unreadable, not text, or not valid
            raise EngagementFileError("the open engagement cannot be read") from exc

    def discard(self) -> None:
        self.path.unlink(missing_ok=True)

    def set_aside(self, now: datetime) -> Path:
        """Move a file that cannot be read out of the way, inside the same private folder."""
        kept = self.path.with_name(f"{self.path.stem}.unreadable-{now:%Y%m%dT%H%M%S}.json")
        os.replace(self.path, kept)
        return kept

    def remember_preparer(self, name: str) -> None:
        """Keep the name typed under "Prepared by" for next time: the name only."""
        _write_atomic(self.folder / PREPARER_FILE, name + "\n")

    def preparer(self) -> str:
        """The remembered name, or empty: a file that is missing, unreadable or not a plain
        name fills nothing in."""
        try:
            text = (self.folder / PREPARER_FILE).read_text(encoding="utf-8").strip()
            return _label.validate_python(text)
        except (OSError, ValueError):
            return ""
