"""The firm's signed periods, client by client, and one of them read back (read-only).

Everything shown comes from the release store: the statements and the sign-off written at a
sign-off and never overwritten since. ``ReleaseStore.load`` checks the statements against the
digest in the sign-off before anything is shown, so an edited or damaged file is reported,
not displayed. Nothing here writes, and nothing here needs a review to be open: the start
screen lists the same periods.
"""

from datetime import date

from pydantic import BaseModel

from auditor_ai.review import ReleaseStore, ReleaseStoreError
from auditor_ai.review.store import Release
from auditor_ai.taxonomy import Taxonomy, TaxonomyError, load_framework
from auditor_ai.web.statements import (
    StatementView,
    archived_views,
    comparison_note,
    comparison_period,
    same_layout,
)

UNREADABLE = "The saved files of this period cannot be read. They were not changed."
NOT_FOUND = "There is no signed period with that client and date on this computer."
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


def _period(store: ReleaseStore, client_id: str, period_end: date) -> tuple[PeriodOut, str]:
    try:
        release = store.load(client_id, period_end)
    except ReleaseStoreError:
        return PeriodOut(
            period_end=period_end.isoformat(),
            period_start="",
            signed_by="",
            signed_on="",
            readable=False,
        ), ""
    signoff = release.signoff
    return PeriodOut(
        period_end=period_end.isoformat(),
        period_start=signoff.period_start.isoformat(),
        signed_by=signoff.signed_by,
        signed_on=signoff.signed_at.date().isoformat(),
        readable=True,
    ), release.statements.entity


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
