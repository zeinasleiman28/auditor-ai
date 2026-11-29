"""The firm's signed periods, client by client, and one of them read back (read-only).

Everything shown comes from the release store: the statements and the sign-off written at a
sign-off and never overwritten since. ``ReleaseStore.load`` checks the statements against the
digest in the sign-off before anything is shown, so an edited or damaged file is reported,
not displayed. Nothing here writes, and nothing here needs a review to be open: the start
screen lists the same periods.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel

from auditor_ai.mapping.saved import SavedMappingsError, from_yaml
from auditor_ai.review import ReleaseStore, ReleaseStoreError, package
from auditor_ai.review.store import Release
from auditor_ai.taxonomy import Taxonomy, TaxonomyError, load_framework
from auditor_ai.web.engagements import long_date, next_period
from auditor_ai.web.statements import (
    StatementView,
    archived_views,
    comparison_note,
    comparison_period,
    same_layout,
)

UNREADABLE = "The saved files of this period cannot be read. They were not changed."
NOT_FOUND = "There is no signed period with that client and date on this computer."
NOT_SAVED_AS_FILE = (
    "This period cannot be saved as one file: its saved files cannot be read, or they were "
    "saved by an earlier version of the program. They were not changed."
)
NOT_AN_ENGAGEMENT_FILE = (
    "This is not an engagement file saved by this program, so it was not opened. Choose a "
    "file whose name ends in .auditorai."
)
NOT_WHAT_IT_HOLDS = (
    "This file does not hold what an engagement file holds, so it was not opened. Nothing "
    "was changed."
)
CHANGED_OR_DAMAGED = (
    "This engagement file was changed or damaged after it was saved, so it was not opened. "
    "Nothing was changed. Save a new copy on the other computer."
)
ALREADY_HERE = "This period is already on this computer. Nothing was changed."
OPEN_REFUSALS = {
    "not_a_zip": NOT_AN_ENGAGEMENT_FILE,
    "too_large": NOT_WHAT_IT_HOLDS,
    "too_many_entries": NOT_WHAT_IT_HOLDS,
    "expands_too_much": NOT_WHAT_IT_HOLDS,
    "bad_name": NOT_WHAT_IT_HOLDS,
    "wrong_entries": NOT_WHAT_IT_HOLDS,
    "bad_manifest": NOT_WHAT_IT_HOLDS,
    "damaged": CHANGED_OR_DAMAGED,
    "digest_mismatch": CHANGED_OR_DAMAGED,
    "not_as_signed": CHANGED_OR_DAMAGED,
}
"""What the page says for each check of ``review/package.py`` that an opened file fails."""
OTHER_LAYOUT = (
    "These signed statements were prepared with another version of the statement layout. "
    "They are kept unchanged on this computer, but cannot be shown line by line here."
)


class PeriodOut(BaseModel):
    period_end: str
    period_start: str
    signed_by: str
    signed_on: str
    readable: bool
    """False when the saved files could not be read back; the period is then only listed."""


class ClientPeriodsOut(BaseModel):
    client_id: str
    entity: str
    """The name on the client's latest readable signed statements; empty when none reads."""
    periods: tuple[PeriodOut, ...]
    """Newest first."""


class HomeClientOut(BaseModel):
    """One client on the firm's home: its latest signed period, then every signed period."""

    client_id: str
    entity: str
    """The name on the client's latest readable signed statements; empty when none reads."""
    latest_period_end: str
    signed_by: str
    """Who signed the latest period; empty when its saved files cannot be read."""
    periods: tuple[PeriodOut, ...]
    """Newest first."""
    currency: str
    """The currency of its latest readable signed statements; empty when none reads."""
    next_period_start: str
    next_period_end: str
    """The period "Start next period" proposes: from the day after the latest signed period
    ended to one year later."""


class HomeOut(BaseModel):
    """What the firm's home lists."""

    clients: tuple[HomeClientOut, ...]
    """The client signed off most recently first."""
    folder: str = ""
    """Where the firm's signed periods are kept on this computer, as the page shows it."""


class OpenedOut(BaseModel):
    """What happened to an engagement file the accountant opened."""

    outcome: Literal["opened", "already"]
    client_id: str
    entity: str
    period_end: str
    message: str


class DifferentPeriodHereError(Exception):
    """The period of an opened file is already on this computer with other content."""


def different_here(client_id: str, period_end: date) -> str:
    return (
        f"The period ending {long_date(period_end)} of client {client_id} is already on this "
        "computer, and it is not the same as the one in this file. Nothing was changed: a "
        "signed period is never replaced."
    )


class ArchivedRowOut(BaseModel):
    code: str
    name: str
    amount: str


class ArchivedLineOut(BaseModel):
    title: str
    amount: str
    total: bool
    accounts: tuple[ArchivedRowOut, ...]
    prior: str | None


class ArchivedFigureOut(BaseModel):
    title: str
    amount: str
    prior: str | None


class ArchivedStatementOut(BaseModel):
    title: str
    rows: tuple[ArchivedLineOut, ...]
    figures: tuple[ArchivedFigureOut, ...]


class ArchivedOut(BaseModel):
    """One signed period as the page shows it: the same shape as the open statements, so the
    same renderer draws both. Amounts are the stored values as text."""

    client_id: str
    entity: str
    period_start: str
    period_end: str
    signed_by: str
    signed_on: str
    ready: bool = True
    signed: bool = True
    currency: str
    statements: tuple[ArchivedStatementOut, ...]
    blocked_by: tuple[str, ...] = ()
    prior_period_end: str | None
    comparison_note: str
    note: str
    """Why the lines are not shown, when they are not."""


def _load(store: ReleaseStore, client_id: str, period_end: date) -> Release | None:
    """The signed period read back and checked, or None when its files cannot be read."""
    try:
        return store.load(client_id, period_end)
    except ReleaseStoreError:
        return None


def _period_out(period_end: date, release: Release | None) -> PeriodOut:
    if release is None:
        return PeriodOut(
            period_end=period_end.isoformat(),
            period_start="",
            signed_by="",
            signed_on="",
            readable=False,
        )
    signoff = release.signoff
    return PeriodOut(
        period_end=period_end.isoformat(),
        period_start=signoff.period_start.isoformat(),
        signed_by=signoff.signed_by,
        signed_on=signoff.signed_at.date().isoformat(),
        readable=True,
    )


def _period(store: ReleaseStore, client_id: str, period_end: date) -> tuple[PeriodOut, str]:
    release = _load(store, client_id, period_end)
    return _period_out(period_end, release), release.statements.entity if release else ""


def signed_periods(store: ReleaseStore) -> tuple[ClientPeriodsOut, ...]:
    """Every client with a signed period, each with its periods newest first."""
    clients = []
    for client_id in store.clients():
        found = [_period(store, client_id, end) for end in reversed(store.periods(client_id))]
        entity = next((name for _, name in found if name), "")
        clients.append(
            ClientPeriodsOut(
                client_id=client_id, entity=entity, periods=tuple(period for period, _ in found)
            )
        )
    return tuple(clients)


def home_clients(store: ReleaseStore) -> tuple[HomeClientOut, ...]:
    """Every client with a signed period, newest activity first: the client whose latest
    sign-off is the most recent leads. A client none of whose periods can be read comes last
    and is listed by its code."""
    found = []
    for client_id in store.clients():
        ends = list(reversed(store.periods(client_id)))
        releases = [_load(store, client_id, end) for end in ends]
        readable = [release for release in releases if release is not None]
        last_signed = max((r.signoff.signed_at.timestamp() for r in readable), default=None)
        periods = tuple(_period_out(end, r) for end, r in zip(ends, releases, strict=True))
        following = next_period(ends[0])
        client = HomeClientOut(
            client_id=client_id,
            entity=readable[0].statements.entity if readable else "",
            latest_period_end=periods[0].period_end,
            signed_by=periods[0].signed_by,
            periods=periods,
            currency=readable[0].statements.currency if readable else "",
            next_period_start=following[0].isoformat(),
            next_period_end=following[1].isoformat(),
        )
        found.append((last_signed is None, -(last_signed or 0.0), client_id, client))
    return tuple(client for *_, client in sorted(found, key=lambda row: row[:3]))


def _statements(views: tuple[StatementView, ...]) -> tuple[ArchivedStatementOut, ...]:
    return tuple(
        ArchivedStatementOut(
            title=view.title,
            rows=tuple(
                ArchivedLineOut(
                    title=row.title,
                    amount=row.amount,
                    total=row.total,
                    accounts=tuple(
                        ArchivedRowOut(code=a.code, name=a.name, amount=a.amount)
                        for a in row.accounts
                    ),
                    prior=row.prior,
                )
                for row in view.rows
            ),
            figures=tuple(
                ArchivedFigureOut(title=f.title, amount=f.amount, prior=f.prior)
                for f in view.figures
            ),
        )
        for view in views
    )


def _layout_of(release: Release) -> Taxonomy | None:
    """The framework as it is on this computer now, when the stored statements were built
    with exactly it; None otherwise."""
    try:
        taxonomy = load_framework(release.statements.framework)
    except (TaxonomyError, OSError):
        return None
    return taxonomy if same_layout(release.statements, taxonomy) else None


def _earlier(store: ReleaseStore, client_id: str, period_end: date) -> Release | None:
    """The signed period before this one, for the comparative column; None when there is
    none or it cannot be read (the period asked for is still shown)."""
    try:
        return store.latest_before(client_id, period_end)
    except ReleaseStoreError:
        return None


def archived(store: ReleaseStore, client_id: str, period_end: str) -> ArchivedOut | None:
    """One signed period, or None when there is no such period. Raises ``ReleaseStoreError``
    when its files exist but cannot be read back as signed."""
    try:
        end = date.fromisoformat(period_end)
        known = end in store.periods(client_id)
    except (ValueError, ReleaseStoreError):  # not a date, or not a client code
        return None
    if not known:
        return None
    release = store.load(client_id, end)
    fs, signoff = release.statements, release.signoff
    taxonomy = _layout_of(release)
    before = _earlier(store, client_id, end)
    prior = before.statements if before is not None and taxonomy is not None else None
    compared = comparison_period(fs, prior)
    return ArchivedOut(
        client_id=client_id,
        entity=fs.entity,
        period_start=fs.period_start.isoformat(),
        period_end=fs.period_end.isoformat(),
        signed_by=signoff.signed_by,
        signed_on=signoff.signed_at.date().isoformat(),
        currency=fs.currency,
        statements=_statements(archived_views(fs, taxonomy, prior)) if taxonomy else (),
        prior_period_end=compared.isoformat() if compared is not None else None,
        comparison_note=comparison_note(fs, prior),
        note="" if taxonomy is not None else OTHER_LAYOUT,
    )


def engagement_file(
    store: ReleaseStore, client_id: str, period_end: str
) -> tuple[str, bytes] | None:
    """One signed period as one engagement file (its generated name and its bytes), or None
    when there is no such period. The period is read back and checked first, exactly as when
    it is shown: a period whose statements no longer match their sign-off, or whose mappings
    are not the ones the sign-off names, raises ``SavedMappingsError`` and is not handed out
    as if it were whole. Nothing is written."""
    try:
        end = date.fromisoformat(period_end)
        known = end in store.periods(client_id)
    except (ValueError, ReleaseStoreError):  # not a date, or not a client code
        return None
    if not known:
        return None
    signoff = store.load(client_id, end).signoff
    files = store.files(client_id, end)
    try:
        mappings = from_yaml(files[package.MAPPINGS].decode("utf-8"), package.MAPPINGS)
    except UnicodeDecodeError as exc:
        raise SavedMappingsError("the mappings are not text") from exc
    if (mappings.client_id, mappings.period_end, mappings.version) != (
        client_id,
        end,
        signoff.mapping_version,
    ):
        raise SavedMappingsError("the mappings are not the ones the sign-off names")
    return package.file_name(client_id, end), package.pack(files, client_id, end)


def open_engagement_file(store: ReleaseStore, data: bytes) -> OpenedOut:
    """Keep the signed period an engagement file holds, once every check has passed
    (``package.unpack``, then ``package.verify``); nothing is written under the private
    folder before that. A period already here is never overwritten: the same content
    answers "already", other content raises ``DifferentPeriodHereError``. Raises
    ``package.PackageError`` for a file that fails a check."""
    manifest, files = package.unpack(data)
    release = package.verify(manifest, files)
    client_id, end = manifest.client_id, manifest.period_end
    told = {
        "client_id": client_id,
        "entity": release.statements.entity,
        "period_end": end.isoformat(),
    }
    if end in store.periods(client_id):
        try:
            same = store.files(client_id, end) == files
        except ReleaseStoreError:  # kept in the earlier layout, or not readable: not the same
            same = False
        if not same:
            raise DifferentPeriodHereError(client_id, end)
        return OpenedOut(outcome="already", message=ALREADY_HERE, **told)
    store.adopt(client_id, end, files)
    return OpenedOut(
        outcome="opened",
        message=(
            f"Opened {release.statements.entity}, period ending {long_date(end)}. It is "
            "listed below like any signed period, and opens read-only."
        ),
        **told,
    )
