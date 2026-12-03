"""The FastAPI application: JSON routes over one ``ReviewSession`` (ADR 0007).

Every ``/api`` route is behind one guard: the per-run token in ``X-Review-Token``
(compared with ``secrets.compare_digest``; 401 with an empty body otherwise) and the
``Origin`` header, which must be the server's own origin when present (403
otherwise; a request without one is a same-origin fetch from an older browser).
Every response carries the security headers; every ``/api`` response is
``Cache-Control: no-store``. Amounts travel only as the strings of ``AmountView``.

The routes work over a ``Workspace`` (increment 6): ``GET /api/status`` says whether a
trial balance is open, ``POST /api/upload`` opens one from the browser, and every review
route answers 409 until the workspace is ready. ``create_app`` still accepts a ready
``AppState``, which is what ``serve FILE`` builds before the server starts.

Nothing here computes an amount, changes a status except through
``ReviewSession.apply`` and ``ReviewSession.correct``, releases except through
``ReviewSession.release``, or writes a file except through ``finalize_sign_off`` (the upload
writes its bytes to a temporary file through ``state.read_upload`` and removes it).
Nothing here logs: account codes appear in paths, so the access log is off (server.py).
"""

import secrets
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, date, datetime
from importlib import resources
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from auditor_ai.config import get_settings
from auditor_ai.export import workbook_bytes
from auditor_ai.ingest import IngestError, reader
from auditor_ai.mapping import SavedMappingsError
from auditor_ai.observability import log_failure
from auditor_ai.review import (
    ReviewAction,
    ReviewError,
    SignOffResult,
    finalize_sign_off,
    package,
    retry_export,
)
from auditor_ai.review.package import PackageError
from auditor_ai.review.store import ReleaseStore, ReleaseStoreError, ReleaseWriteError
from auditor_ai.web.asking import (
    BUSY,
    ActionOut,
    AskIn,
    AskOut,
    actions_out,
    ask_out,
    assistant_of,
    engagement_of,
)
from auditor_ai.web.engagements import EngagementRefusedError, NewEngagementIn, new_engagement
from auditor_ai.web.events import ReviewEvent
from auditor_ai.web.history import (
    NOT_FOUND,
    NOT_SAVED_AS_FILE,
    NOT_WHAT_IT_HOLDS,
    OPEN_REFUSALS,
    UNREADABLE,
    ArchivedOut,
    ClientPeriodsOut,
    DifferentPeriodHereError,
    HomeOut,
    OpenedOut,
    archived,
    different_here,
    engagement_file,
    home_clients,
    open_engagement_file,
    signed_periods,
)
from auditor_ai.web.period import (
    currency_for_import,
    expected_period,
    period_for_import,
    today,
)
from auditor_ai.web.queue import (
    QueueRow,
    QueueStatus,
    amount_text,
    build_queue,
    counts,
    empty_queue_reason,
    line_options,
    sort_rows,
)
from auditor_ai.web.reading import ImportPreviewOut, ReadingOut, latest_currency
from auditor_ai.web.state import (
    FAILED_MESSAGE,
    REFUSED_MESSAGE,
    YOY_GATE,
    AppState,
    ImportForm,
    NotSavedError,
    Phase,
    PreviewForm,
    StatusOut,
    Workspace,
    check_columns,
    continue_engagement,
    display_name,
    missing_suggestions,
    preview_upload,
    read_upload,
    release,
    review_without_last_period,
    save_progress,
    suggest_again,
)
from auditor_ai.web.statements import comparison_note, comparison_period, statement_views
from auditor_ai.web.summary import collect, summary_text
from auditor_ai.web.wording import (
    EMPTY_MESSAGE,
    EVENT_LABELS,
    SET_ASIDE_REASON,
    ai_missing_message,
    plain_gate,
    plain_move,
    plain_problems,
    review_message,
    set_aside_message,
)

__all__ = ["TOKEN_HEADER", "AppState", "Workspace", "create_app"]

TOKEN_HEADER = "X-Review-Token"  # noqa: S105 (a header name, not a secret)
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
STATIC = resources.files("auditor_ai.web") / "static"
ASSETS = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}
"""The only two files ``/static/{name}`` serves; anything else is 404 (no path traversal)."""
UPLOAD_MEDIA_TYPE = "application/octet-stream"


# --- Wire models (amounts are strings; nothing here is a number but counts and confidence) ---


class AmountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    currency: str
    debit: str
    credit: str


class RowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    name: str
    chart_class: str | None
    balance_side: str
    amounts: tuple[AmountOut, ...]
    line_id: str | None
    line_title: str | None
    confidence: float | None
    source: str | None
    status: QueueStatus
    flags: tuple[str, ...]
    hard_flags: int
    rationale: str | None
    abstain_reason: str | None
    certainty: str | None
    reasons: tuple[str, ...]
    why_not_automatic: str | None
    suggested_by: str
    explanation: str | None
    pinned: bool
    line_order: int | None
    period_mark: str | None


class EventOut(BaseModel):
    at: datetime
    who: str
    action: str
    label: str
    """The action in plain words ("Approved", "Changed", ...)."""
    code: str
    old_line_id: str | None
    new_line_id: str | None
    old_line_title: str | None
    new_line_title: str | None
    note: str | None


class EngagementOut(BaseModel):
    entity: str
    period_start: str
    period_end: str
    currencies: tuple[str, ...]
    client_id: str
    reviewer: str
    file_name: str
    counts: dict[str, int]
    propose_summary: str
    signed: bool
    empty_reason: str | None
    """Why no account has a proposal (and what to do), or None once anything was proposed."""
    empty_message: str | None
    """The same, as the page says it (no option name)."""
    saved_as_you_go: bool
    """Whether every decision is written to disk as it is made (a lost connection loses none)."""
    ai_missing: int
    """Accounts the AI gave no answer for and that still have no decision."""
    ai_message: str | None
    """What the page says about them, with the one action to take; None when there are none."""
    set_aside_count: int
    """Accounts with a zero balance that were set aside (listed read-only in "Zero balance")."""
    set_aside_note: str | None
    """The one note about them; None when there are none."""


class QueueOut(BaseModel):
    rows: tuple[RowOut, ...]


class SetAsideRowOut(BaseModel):
    """One account with a zero balance, as the read-only "Zero balance" list shows it."""

    code: str
    name: str
    amounts: tuple[AmountOut, ...]
    reason: str


class SetAsideOut(BaseModel):
    rows: tuple[SetAsideRowOut, ...]


class AccountOut(BaseModel):
    row: RowOut
    events: tuple[EventOut, ...]
    notes_count: int


class LineOptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    line_id: str
    title: str
    violates: tuple[str, ...]
    reason: str | None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "correct", "skip"]
    line_id: str | None = None
    note: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class DecisionOut(BaseModel):
    row: RowOut
    counts: dict[str, int]
    warnings: tuple[str, ...] = ()
    """Chart-rule violations a correction overrode; the rationale records them too."""


class BulkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codes: list[str]
    action: Literal["approve", "reject"]


class BulkOut(BaseModel):
    applied: int
    counts: dict[str, int]


class GroupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codes: list[str]


class GateOut(BaseModel):
    gate: str
    passed: bool
    details: tuple[str, ...]
    title: str
    plain: tuple[str, ...]
    """The check's title and its details as the page shows them."""


class MoveOut(BaseModel):
    line_id: str
    detail: str
    acknowledged: bool
    text: str
    """The move as the page shows it: the line's title and the two amounts."""


class ReleaseOut(BaseModel):
    gates: tuple[GateOut, ...]
    moves: tuple[MoveOut, ...]
    ready: bool
    signed: bool


class AccountAmountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    name: str
    amount: str


class StatementRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    amount: str
    total: bool
    accounts: tuple[AccountAmountOut, ...]
    prior: str | None
    """The line's amount in the last signed period, as stored; None when there is none to
    compare with, empty when the line had no amount then."""


class FigureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    amount: str
    prior: str | None


class StatementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    rows: tuple[StatementRowOut, ...]
    figures: tuple[FigureOut, ...]


class BlockedOut(BaseModel):
    title: str
    plain: tuple[str, ...]


class StatementsOut(BaseModel):
    """The statements as the page shows them, or why they cannot be shown yet. Amounts are
    the builder's values as text; there is never a partial total."""

    ready: bool
    signed: bool
    currency: str | None
    statements: tuple[StatementOut, ...]
    blocked_by: tuple[BlockedOut, ...]
    """The checks that are not OK yet, in accounting words, with the accounts involved."""
    period_end: str | None = None
    prior_period_end: str | None = None
    """The end of the last signed period shown beside this one; None when none is shown."""
    comparison_note: str = ""
    """Why a signed earlier period is not shown beside this one, when it is not."""


class AcknowledgeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str


class SignOffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: str
    confirm: bool


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


class SignOffOut(BaseModel):
    mappings_version: str
    mappings_path: str
    statements_path: str
    signoff_path: str
    export_path: str | None
    export_error: str | None
    """Set when the release is saved but the workbook was not written; posting the sign-off
    again retries the export alone."""


# --- Refusals ---------------------------------------------------------------------------------


class _UnauthorizedError(Exception):
    """A missing or wrong token: 401 with an empty body, by design."""


class RefusalError(Exception):
    """A request the server will not carry out, answered for two readers at once: ``detail``
    is the short constant the tests and the audit trail know, ``message`` is the sentence the
    page shows the accountant, and ``problems`` lists the rows of a refused file."""

    def __init__(
        self, status: int, detail: str, message: str, problems: Sequence[str] = ()
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.message = message
        self.problems = tuple(problems)


def _not_open_message() -> str:
    return "No trial balance is imported in this engagement yet. Open Data and import it first."


NO_ENGAGEMENT_MESSAGE = (
    "No engagement is open, so there is nowhere to import this file. Go to Home, choose New "
    "engagement, then import the trial balance inside it."
)
COLUMNS_NOT_CHOSEN = "Choose the row of the titles and the columns first."
NOTHING_TO_REPLACE_MESSAGE = (
    "There is no trial balance to replace here. A trial balance can be replaced only before "
    "the sign-off, in an engagement opened from Home."
)
CONFIRM_REPLACE_MESSAGE = (
    "The trial balance is replaced only after you confirm. Nothing was changed."
)


SIGNED_MESSAGE = "These statements are already signed off. Nothing was changed."
NOT_SAVED_MESSAGE = (
    "Your decision is kept, but it could not be saved on this computer: if the window closes "
    "now it is lost. Check that the disk is not full; your next decision saves everything "
    "again."
)
NOT_SIGNED_MESSAGE = (
    "Sign off this review before starting another trial balance. To leave it unfinished, "
    "close the window: it is saved and can be continued or discarded next time."
)
NOTHING_MISSING_MESSAGE = (
    "Every account already has a suggestion or a decision. There is nothing to ask the AI again."
)
NOTHING_WAITING_MESSAGE = (
    "No file is waiting for that choice any more. Choose the trial balance file again."
)
NOTHING_SAVED_MESSAGE = "There is no open engagement to continue. Start a new engagement from Home."
UNFINISHED_MESSAGE = (
    "An engagement is already open. Continue it or discard it on Home before starting another."
)
CONFIRM_DISCARD_MESSAGE = (
    "The open engagement is discarded only after you confirm. Nothing was changed."
)
ENGAGEMENT_NOT_SAVED_MESSAGE = (
    "The engagement could not be saved on this computer, so it was not created. Check that "
    "the disk is not full, then try again."
)
OPEN_FROM_HOME_MESSAGE = (
    "An engagement file is opened from Home. Go to Home first, then choose Open an engagement file."
)
FILE_NOT_KEPT_MESSAGE = (
    "The engagement file is good, but it could not be saved on this computer. Nothing was "
    "changed. Check that the disk is not full, then open the file again."
)
CANNOT_LEAVE_MESSAGE = (
    "This engagement cannot be left for Home right now. If a file is being prepared, wait "
    "for it to finish, then try again."
)
UNKNOWN_ACCOUNT_MESSAGE = "This account is not in the trial balance. Reload the page."
WAITING = (QueueStatus.NEEDS_REVIEW, QueueStatus.PROPOSED)


def _one_by_one(codes: list[str]) -> RefusalError:
    listed = ", ".join(codes)
    return RefusalError(
        400,
        f"needs an individual decision: {listed}",
        f"These accounts must be decided one by one: {listed}. Nothing was approved.",
    )


def _already_open_message() -> str:
    return (
        "A trial balance is already open in this engagement. To use another file, open Data "
        "and choose Replace the trial balance."
    )


def _form_from[F: BaseModel](query: Any, model: type[F]) -> F:
    """The screen's fields as an ``ImportForm``, a ``PreviewForm`` or the engagement dialog;
    a 422 names fields, never values."""
    try:
        return model.model_validate(dict(query))
    except ValidationError as exc:
        fields = sorted(
            {".".join(str(p) for p in e["loc"]) or "form" for e in exc.errors(include_input=False)}
        )
        raise RefusalError(
            422,
            f"invalid form: {', '.join(fields)}",
            "Something is missing or wrong in the details you entered. Check them and try again.",
        ) from exc


def _file_type(extension: str | None, request: Request) -> str:
    """The file's extension, once its name and the way it was sent are both acceptable."""
    if extension is None:
        raise RefusalError(422, "unsupported file type", "Choose a .csv, .xlsx or .xls file.")
    if request.headers.get("content-type", "").split(";")[0].strip() != UPLOAD_MEDIA_TYPE:
        raise RefusalError(
            415,
            "unsupported media type",
            "The file could not be received. Choose it again and press Start.",
        )
    return extension


def _too_large(cap: int) -> str:
    return (
        f"The file is larger than {cap // (1024 * 1024)} MB. Export the trial balance "
        "again with the account rows only."
    )


async def _read_capped(request: Request, cap: int) -> bytes | None:
    """The body as sent, or None as soon as it passes ``cap`` bytes (Content-Length is not
    trusted: a client can lie about it, so the stream itself is counted)."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > cap:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


# --- The application -------------------------------------------------------------------------


def create_app(given: AppState | Workspace) -> FastAPI:  # noqa: PLR0915 (one closure per route)
    workspace = given if isinstance(given, Workspace) else Workspace.ready(given)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(_UnauthorizedError)
    async def unauthorized(request: Request, exc: _UnauthorizedError) -> Response:
        return Response(status_code=401)

    @app.exception_handler(RefusalError)
    async def refused(request: Request, exc: RefusalError) -> Response:
        return JSONResponse(
            {"detail": exc.detail, "message": exc.message, "problems": list(exc.problems)},
            status_code=exc.status,
        )

    @app.exception_handler(NotSavedError)
    async def not_saved(request: Request, exc: NotSavedError) -> Response:
        return JSONResponse(
            {
                "detail": "the review could not be saved",
                "message": NOT_SAVED_MESSAGE,
                "problems": [],
                "kept": True,  # the decision stands in memory: the page shows it as decided
            },
            status_code=500,
        )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def guard(request: Request) -> None:
        given_token = request.headers.get(TOKEN_HEADER, "")
        if not secrets.compare_digest(given_token.encode("utf-8"), workspace.token.encode("utf-8")):
            raise _UnauthorizedError
        origin = request.headers.get("origin")
        own = "http://" + request.headers.get("host", "")  # the server's own origin
        if origin is not None and origin != own:
            raise HTTPException(403, "forbidden origin")

    api = APIRouter(prefix="/api", dependencies=[Depends(guard)])

    # --- the workspace ---

    def current() -> AppState:
        """The open review, or a 409 the start screen understands."""
        if workspace.phase is not Phase.READY or workspace.state is None:
            raise RefusalError(409, "no trial balance is open", _not_open_message())
        return workspace.state

    # --- helpers over the session (never over the domain directly) ---

    def rows(state: AppState) -> list[QueueRow]:
        return sort_rows(build_queue(state.session, state.rules, last_lines=state.last_lines))

    def row_for(state: AppState, code: str) -> QueueRow:
        for row in rows(state):
            if row.code == code:
                return row
        raise RefusalError(404, "unknown account", UNKNOWN_ACCOUNT_MESSAGE)

    def set_aside_rows(state: AppState) -> list[SetAsideRowOut]:
        """The zero-balance accounts nobody has decided, in trial balance order. One with a
        decision (a hand-written mapping, or a review saved before they were set aside) is in
        the review like any other and is not listed here."""
        decided = {d.account.code for d in state.session.decisions}
        wanted = [code for code in state.set_aside if code not in decided]
        by_code: dict[str, list[AmountOut]] = {code: [] for code in wanted}
        names: dict[str, str] = {}
        for row in state.session.tb.rows:
            if row.account_code in by_code:
                names.setdefault(row.account_code, row.account_name)
                by_code[row.account_code].append(
                    AmountOut(
                        currency=row.currency,
                        debit=amount_text(row.debit),
                        credit=amount_text(row.credit),
                    )
                )
        return [
            SetAsideRowOut(
                code=code, name=names[code], amounts=tuple(by_code[code]), reason=SET_ASIDE_REASON
            )
            for code in wanted
        ]

    def tally(state: AppState) -> dict[str, int]:
        return {status.value: n for status, n in counts(rows(state)).items()}

    def not_signed(state: AppState) -> None:
        if state.signed is not None:
            raise RefusalError(409, "already signed off", SIGNED_MESSAGE)

    def event_out(state: AppState, event: ReviewEvent) -> EventOut:
        titles = state.taxonomy.lines_by_id()

        def title(line_id: str | None) -> str | None:
            line = titles.get(line_id) if line_id is not None else None
            return line.title if line is not None else line_id

        return EventOut(
            at=event.at,
            who=event.who,
            action=event.action,
            label=EVENT_LABELS.get(event.action, event.action),
            code=event.code,
            old_line_id=event.old_line_id,
            new_line_id=event.new_line_id,
            old_line_title=title(event.old_line_id),
            new_line_title=title(event.new_line_id),
            note=event.note,
        )

    def record(  # noqa: PLR0913 (one audit event, every field named)
        state: AppState,
        action: str,
        code: str,
        *,
        old: str | None,
        new: str | None,
        note: str | None,
    ) -> None:
        state.events.append(
            ReviewEvent(datetime.now(UTC), state.session.reviewer, action, code, old, new, note)
        )

    def current_line(state: AppState, code: str) -> str | None:
        return next(
            (d.target_line_id for d in state.session.decisions if d.account.code == code), None
        )

    # --- the page (no token: the browser needs it before it can read the fragment) ---

    @app.get("/")
    def index() -> Response:
        text = (STATIC / "index.html").read_text(encoding="utf-8")
        return Response(text, media_type="text/html; charset=utf-8")

    @app.get("/static/{name}")
    def asset(name: str) -> Response:
        media_type = ASSETS.get(name)
        if media_type is None:
            raise HTTPException(404, "no such file")
        return Response((STATIC / name).read_text(encoding="utf-8"), media_type=media_type)

    # --- the workspace routes ---

    @api.get("/status")
    def status() -> StatusOut:
        return workspace.status()

    def last_currency(client_id: str) -> str | None:
        """The currency of the client's last signed period, when it can be read."""
        if workspace.releases is None:
            return None
        return latest_currency(workspace.releases, client_id)

    def signed_ends(client_id: str) -> list[date]:
        """The client's signed period ends, oldest first: none is ever imported again."""
        return workspace.releases.periods(client_id) if workspace.releases is not None else []

    @api.post("/engagement/open")
    async def open_engagement(request: Request) -> StatusOut:
        """ "New engagement" on Home: one client, entered once and checked here (the
        client's code), then kept on the disk before any file is imported (ADR 0013). No
        period is asked: it comes from the trial balance (ADR 0015); "Start next period"
        stores the period expected. Still one engagement at a time."""
        try:
            sent = await request.json()
        except ValueError:
            sent = None
        body = _form_from(sent if isinstance(sent, dict) else {}, NewEngagementIn)
        try:
            engagement = await run_in_threadpool(new_engagement, body, workspace.releases)
        except EngagementRefusedError as exc:
            raise RefusalError(422, exc.detail, exc.message) from exc
        try:
            opened = await run_in_threadpool(workspace.open_engagement, engagement)
        except OSError as exc:
            log_failure("open_engagement_not_saved", exc)
            raise RefusalError(
                503, "the engagement could not be saved", ENGAGEMENT_NOT_SAVED_MESSAGE
            ) from exc
        if not opened:
            raise RefusalError(409, "an engagement is already open", UNFINISHED_MESSAGE)
        return workspace.status()

    @api.post("/engagement/close")
    def close_engagement() -> StatusOut:
        """ "Home" in the top bar: leave the open engagement where it is on this computer
        (every decision is already saved) and show Home, where it waits to be continued or
        discarded. A signed one is simply left, as ``/api/new`` leaves it."""
        if not (workspace.close() or workspace.start_over()):
            raise RefusalError(409, "the engagement cannot be left now", CANNOT_LEAVE_MESSAGE)
        return workspace.status()

    @api.post("/upload")
    async def upload(request: Request) -> StatusOut:
        """The trial balance, imported inside the open engagement (ADR 0013): raw bytes in
        the body, the file's options as query parameters. The client, the currency and the
        preparer are the engagement's; nothing in the request names them. The period is the
        one confirmed on the import screen, read and checked again here (ADR 0015).
        A refused file leaves the import panel open for another."""
        sent = _form_from(request.query_params, ImportForm)
        extension = _file_type(sent.extension, request)
        if workspace.phase is Phase.WORKING:
            raise RefusalError(
                409,
                "a trial balance is being prepared",
                "The file you chose is still being prepared. Wait for it to finish.",
            )
        if workspace.unfinished() is not None:  # Home offers continue or discard
            raise RefusalError(409, "an unfinished review is saved", UNFINISHED_MESSAGE)
        if workspace.phase is Phase.READY or workspace.pipeline is None:
            raise RefusalError(409, "a trial balance is already open", _already_open_message())
        engagement = workspace.engagement
        if engagement is None:
            raise RefusalError(409, "no engagement is open", NO_ENGAGEMENT_MESSAGE)
        try:
            period = await run_in_threadpool(
                period_for_import,
                sent.period_from,
                sent.period_to,
                expected=expected_period(engagement),
                signed_ends=signed_ends(engagement.client_id),
                now=today(),
            )
            currency = currency_for_import(
                sent.confirmed_currency,
                expected=engagement.currency,
                from_column=sent.col_currency is not None,
            )
        except EngagementRefusedError as exc:
            raise RefusalError(422, exc.detail, exc.message) from exc
        form = sent.for_engagement(engagement, period, currency)
        if not workspace.claim(display_name(form.file_name)):  # pragma: no cover (a race)
            raise RefusalError(409, "a trial balance is already open", _already_open_message())
        cap = reader.MAX_FILE_BYTES
        data = await _read_capped(request, cap)
        if data is None:
            workspace.fail(_too_large(cap))
            raise RefusalError(413, "file too large", _too_large(cap))
        started = await run_in_threadpool(read_upload, workspace, form, extension, data)
        status = workspace.status()
        if not started:
            if status.problems:
                raise RefusalError(422, "the file was refused", status.message, status.problems)
            raise RefusalError(500, "preparing the review failed", status.message)
        return status

    @api.post("/upload/preview")
    async def upload_preview(request: Request) -> ImportPreviewOut:
        """What the chosen file holds, before anything is imported: every worksheet, the
        row that looks like the column titles, the columns recognised and the first rows.
        The same checks as the upload (type, size, the safe reader); nothing is kept,
        nothing is decided, and the workspace is not touched. Only inside an open engagement
        with no trial balance yet, which is where a file is imported."""
        form = _form_from(request.query_params, PreviewForm)
        extension = _file_type(form.extension, request)
        if workspace.pipeline is None or workspace.phase not in (Phase.EMPTY, Phase.FAILED):
            raise RefusalError(409, "a trial balance is already open", _already_open_message())
        engagement = workspace.engagement
        if engagement is None:
            raise RefusalError(409, "no engagement is open", NO_ENGAGEMENT_MESSAGE)
        cap = reader.MAX_FILE_BYTES
        data = await _read_capped(request, cap)
        if data is None:
            raise RefusalError(413, "file too large", _too_large(cap))
        try:
            remembered = workspace.remembered_layouts()
            return await run_in_threadpool(
                preview_upload,
                extension,
                data,
                form.encoding,
                remembered,
                file_name=form.file_name,
                expected=expected_period(engagement),
                signed_ends=signed_ends(engagement.client_id),
                number_format=form.number_format,
                detect_parent_accounts=form.detect_parent_accounts,
                expected_currency=engagement.currency,
                last_currency=last_currency(engagement.client_id),
            )
        except IngestError as exc:
            log_failure("preview_refused", exc)
            problems = list(plain_problems(exc.errors, exc.sheet))
            raise RefusalError(422, "the file was refused", REFUSED_MESSAGE, problems) from exc
        except Exception as exc:
            log_failure("preview_failed", exc, with_traceback=True)
            raise RefusalError(500, "reading the file failed", FAILED_MESSAGE) from exc

    @api.post("/upload/columns")
    async def upload_columns(request: Request) -> ReadingOut:
        """The worksheet read with the columns the accountant chose on the import screen,
        before importing: the accounts, the control totals and the rows that may be summary
        accounts, so that the import is tied to what was shown (F-04). The same fields as
        the import and the same checks as the preview; nothing is kept, nothing is decided,
        and the workspace is not touched."""
        form = _form_from(request.query_params, ImportForm)
        extension = _file_type(form.extension, request)
        if workspace.pipeline is None or workspace.phase not in (Phase.EMPTY, Phase.FAILED):
            raise RefusalError(409, "a trial balance is already open", _already_open_message())
        engagement = workspace.engagement
        if engagement is None:
            raise RefusalError(409, "no engagement is open", NO_ENGAGEMENT_MESSAGE)
        if form.header_row is None or form.columns is None:
            raise RefusalError(422, "invalid form: header_row", COLUMNS_NOT_CHOSEN)
        cap = reader.MAX_FILE_BYTES
        data = await _read_capped(request, cap)
        if data is None:
            raise RefusalError(413, "file too large", _too_large(cap))
        try:
            currency = currency_for_import(
                form.confirmed_currency,
                expected=engagement.currency,
                from_column=form.col_currency is not None,
            )
        except EngagementRefusedError as exc:
            raise RefusalError(422, exc.detail, exc.message) from exc
        try:
            return await run_in_threadpool(check_columns, extension, data, form, currency)
        except IngestError as exc:
            log_failure("columns_refused", exc)
            problems = list(plain_problems(exc.errors, exc.sheet))
            raise RefusalError(422, "the file was refused", REFUSED_MESSAGE, problems) from exc
        except Exception as exc:
            log_failure("columns_failed", exc, with_traceback=True)
            raise RefusalError(500, "reading the file failed", FAILED_MESSAGE) from exc

    @api.post("/trial-balance/replace")
    def replace_trial_balance(body: ConfirmIn) -> StatusOut:
        """ "Replace the trial balance" in Data, before the sign-off: the review of the file
        in hand is thrown away with every decision made on it, and the engagement goes back
        to its import panel with its details kept. The page asks once before it sends the
        confirmation."""
        if not body.confirm:
            raise RefusalError(422, "confirm must be true", CONFIRM_REPLACE_MESSAGE)
        if not workspace.replace_trial_balance():
            raise RefusalError(409, "no trial balance to replace", NOTHING_TO_REPLACE_MESSAGE)
        return workspace.status()

    @api.post("/upload/continue-without-last-period")
    def continue_without_last_period() -> StatusOut:
        """The accountant's click after "last period's choices could not be read": go on
        without them. The default is to stop; nothing continues without this request."""
        if not review_without_last_period(workspace):
            raise RefusalError(409, "no upload is waiting", NOTHING_WAITING_MESSAGE)
        return workspace.status()

    @api.post("/suggestions/retry")
    def retry_suggestions() -> StatusOut:
        """ "Try again": ask the AI once more, only about the accounts it gave no answer for
        and that nobody has decided since (increment 7). The review is out of reach while it
        runs, as during an upload, and comes back whatever the AI does."""
        state = current()
        if not missing_suggestions(state) or not suggest_again(workspace):
            raise RefusalError(409, "no account is waiting for the AI", NOTHING_MISSING_MESSAGE)
        return workspace.status()

    @api.post("/new")
    def new_trial_balance() -> StatusOut:
        """After a sign-off: back to the start screen for the next trial balance, with nothing
        of this one left in memory (increment 7). Still one review at a time."""
        if not workspace.start_over():
            raise RefusalError(409, "the review is not signed off", NOT_SIGNED_MESSAGE)
        return workspace.status()

    @api.post("/saved-review/continue")
    def continue_saved_review() -> StatusOut:
        """Open the engagement that was left open, with its review if a trial balance was
        imported (increment 7): a closed window lost nothing."""
        if not continue_engagement(workspace):
            message = workspace.status().notice or NOTHING_SAVED_MESSAGE
            raise RefusalError(409, "the saved review was not opened", message)
        return workspace.status()

    @api.post("/saved-review/discard")
    def discard_saved_review(body: ConfirmIn) -> StatusOut:
        """Delete the engagement left open, with its review; the page asks once before it
        sends the confirmation."""
        if not body.confirm:
            raise RefusalError(422, "confirm must be true", CONFIRM_DISCARD_MESSAGE)
        if not workspace.discard_saved():
            raise RefusalError(409, "no saved review to discard", NOTHING_SAVED_MESSAGE)
        return workspace.status()

    # --- the review routes ---

    @api.get("/engagement")
    def engagement() -> EngagementOut:
        state = current()
        tb = state.session.tb
        missing = len(missing_suggestions(state))
        aside = len(set_aside_rows(state))
        reason = empty_queue_reason(
            rows(state), agent_ran=state.agent_ran, saved_found=state.saved_found
        )
        return EngagementOut(
            entity=tb.entity,
            period_start=tb.period_start.isoformat(),
            period_end=tb.period_end.isoformat(),
            currencies=tuple(sorted({r.currency for r in tb.rows})),
            client_id=state.session.client_id,
            reviewer=state.session.reviewer,
            file_name=state.file_name,
            counts=tally(state),
            propose_summary=state.propose_summary,
            signed=state.signed is not None,
            empty_reason=reason,
            # "No suggestions were made" would hide the cause when the AI did not answer.
            empty_message=EMPTY_MESSAGE if reason is not None and not missing else None,
            saved_as_you_go=state.saves_to is not None,
            ai_missing=missing,
            ai_message=ai_missing_message(missing) if missing else None,
            set_aside_count=aside,
            set_aside_note=set_aside_message(aside) if aside else None,
        )

    @api.get("/queue")
    def queue() -> QueueOut:
        state = current()
        return QueueOut(rows=tuple(RowOut.model_validate(r) for r in rows(state)))

    @api.get("/set-aside")
    def set_aside() -> SetAsideOut:
        """The accounts with a zero balance that were set aside. Read-only: there is no route
        to decide one, and none is needed, since they change no figure."""
        return SetAsideOut(rows=tuple(set_aside_rows(current())))

    @api.get("/accounts/{code}")
    def account(code: str) -> AccountOut:
        state = current()
        return AccountOut(
            row=RowOut.model_validate(row_for(state, code)),
            events=tuple(event_out(state, e) for e in state.events.for_code(code)),
            notes_count=len(state.notes),
        )

    @api.get("/accounts/{code}/lines")
    def lines(code: str, q: str = "") -> list[LineOptionOut]:
        state = current()
        row_for(state, code)
        return [
            LineOptionOut.model_validate(o)
            for o in line_options(state.session, state.rules, code, q)
        ]

    @api.post("/accounts/{code}/decision")
    def decide(code: str, body: DecisionIn) -> DecisionOut:
        state = current()
        with state.lock:
            not_signed(state)
            row_for(state, code)
            old = current_line(state, code)
            try:
                if body.action == "correct":
                    if not body.line_id or body.note is None:
                        raise RefusalError(
                            422,
                            "a correction needs a line_id and a note",
                            "Choose a line and write a short note before saving.",
                        )
                    warnings = state.session.correct(code, body.line_id, body.note)
                else:
                    warnings = state.session.apply(code, ReviewAction(body.action))
            except ReviewError as exc:
                raise RefusalError(400, str(exc), review_message(exc)) from exc
            record(state, body.action, code, old=old, new=current_line(state, code), note=body.note)
            save_progress(state)
            return DecisionOut(
                row=RowOut.model_validate(row_for(state, code)),
                counts=tally(state),
                warnings=tuple(warnings),
            )

    @api.post("/decisions/bulk")
    def bulk(body: BulkIn) -> BulkOut:
        state = current()
        with state.lock:
            not_signed(state)
            known = {r.code for r in rows(state)}
            proposed = {d.account.code for d in state.session.decisions}
            codes = list(dict.fromkeys(body.codes))  # a repeated code is applied once
            bad = sorted(c for c in codes if c not in known or c not in proposed)
            if bad:
                raise RefusalError(
                    400,
                    f"no proposal for: {', '.join(bad)}",
                    f"Some selected accounts have no suggested line yet: {', '.join(bad)}. "
                    "Choose their lines one by one.",
                )
            by_code = {r.code: r for r in rows(state)}
            pinned = [c for c in codes if by_code[c].pinned]
            if body.action == "approve" and pinned:
                raise _one_by_one(pinned)
            for code in codes:
                old = current_line(state, code)
                try:
                    state.session.apply(code, ReviewAction(body.action))
                except ReviewError as exc:  # pragma: no cover (every code was checked above)
                    raise RefusalError(400, str(exc), review_message(exc)) from exc
                record(state, body.action, code, old=old, new=current_line(state, code), note=None)
            save_progress(state)
            return BulkOut(applied=len(codes), counts=tally(state))

    @api.post("/lines/{line_id}/approve")
    def approve_group(line_id: str, body: GroupIn) -> BulkOut:
        """Approve the waiting accounts of one statement line in one request, as the event
        ``group-approve``. Refused as a whole, nothing changed, when a code is unknown, is not
        on this line, is already decided, or is pinned to an individual decision (UI rule 4):
        a rule enforced only in the page could be bypassed by calling the API directly."""
        state = current()
        with state.lock:
            not_signed(state)
            by_code = {r.code: r for r in rows(state)}
            codes = list(dict.fromkeys(body.codes))
            if not codes:
                raise RefusalError(400, "no codes", "Select at least one account.")
            unknown = [c for c in codes if c not in by_code]
            if unknown:
                raise RefusalError(
                    400,
                    f"unknown: {', '.join(unknown)}",
                    f"Some accounts are not in the trial balance: {', '.join(unknown)}. "
                    "Reload the page and try again.",
                )
            elsewhere = [c for c in codes if by_code[c].line_id != line_id]
            if elsewhere:
                raise RefusalError(
                    400,
                    f"not on this line: {', '.join(elsewhere)}",
                    f"Some accounts are no longer under this line: {', '.join(elsewhere)}. "
                    "Reload the page and try again.",
                )
            decided = [c for c in codes if by_code[c].status not in WAITING]
            if decided:
                raise RefusalError(
                    400,
                    f"already decided: {', '.join(decided)}",
                    f"Some accounts in this group were already decided: {', '.join(decided)}. "
                    "Reload the page and try again.",
                )
            pinned = [c for c in codes if by_code[c].pinned]
            if pinned:
                raise _one_by_one(pinned)
            for code in codes:
                old = current_line(state, code)
                state.session.apply(code, ReviewAction.APPROVE)
                record(
                    state, "group-approve", code, old=old, new=current_line(state, code), note=None
                )
            save_progress(state)
            return BulkOut(applied=len(codes), counts=tally(state))

    def release_view(state: AppState) -> ReleaseOut:
        released = release(state)
        pending = {
            d.partition(":")[0]
            for r in released.report.results
            if r.gate == YOY_GATE and not r.passed
            for d in r.details
        }
        return ReleaseOut(
            gates=tuple(
                GateOut(
                    gate=r.gate,
                    passed=r.passed,
                    details=r.details,
                    title=(plain := plain_gate(r, state.taxonomy))[0],
                    plain=plain[1],
                )
                for r in released.report.results
            ),
            moves=tuple(
                MoveOut(
                    line_id=line_id,
                    detail=detail,
                    acknowledged=line_id not in pending,
                    text=plain_move(detail, state.taxonomy),
                )
                for line_id, detail in state.move_details.items()
            ),
            ready=released.ready_for_sign_off,
            signed=state.signed is not None,
        )

    @api.get("/release")
    def release_route() -> ReleaseOut:
        return release_view(current())

    @api.get("/statements")
    def statements() -> StatementsOut:
        """The statements the accountant is about to sign, or has signed (increment 7): the
        same view for both. Only when every check passes, exactly as ``try_release`` decides;
        otherwise the checks that block them, and no figure at all."""
        state = current()
        released = release(state)
        fs = released.statements
        if fs is None:
            blocked = (plain_gate(r, state.taxonomy) for r in released.report.failures)
            return StatementsOut(
                ready=False,
                signed=False,
                currency=None,
                statements=(),
                blocked_by=tuple(BlockedOut(title=title, plain=plain) for title, plain in blocked),
            )
        session = state.session
        before = session.prior.statements if session.prior is not None else None
        views = statement_views(fs, session.tb, session.decisions, state.taxonomy, before)
        compared = comparison_period(fs, before)
        return StatementsOut(
            ready=True,
            signed=state.signed is not None,
            currency=fs.currency,
            statements=tuple(StatementOut.model_validate(view) for view in views),
            blocked_by=(),
            period_end=fs.period_end.isoformat(),
            prior_period_end=compared.isoformat() if compared is not None else None,
            comparison_note=comparison_note(fs, before),
        )

    @api.post("/release/acknowledge")
    def acknowledge(body: AcknowledgeIn) -> ReleaseOut:
        state = current()
        with state.lock:
            not_signed(state)
            try:
                state.session.acknowledge(body.line_id)
            except ReviewError as exc:
                raise RefusalError(400, str(exc), review_message(exc)) from exc
            record(state, "acknowledge", "", old=body.line_id, new=body.line_id, note=None)
            save_progress(state)
            return release_view(state)

    @api.post("/sign-off")
    def sign_off(body: SignOffIn) -> SignOffOut:
        state = current()
        with state.lock:
            return sign_off_locked(state, body)

    def sign_off_locked(state: AppState, body: SignOffIn) -> SignOffOut:
        if not body.confirm:
            raise RefusalError(422, "confirm must be true", "Tick the confirmation box first.")
        if body.reviewer != state.session.reviewer:
            raise RefusalError(
                403,
                "the reviewer's name does not match this session",
                "Type your name exactly as it was entered under Prepared by for this engagement.",
            )
        if state.signed is not None and state.signed.export_error is not None:
            return export_again(state, state.signed)
        not_signed(state)
        released = release(state)
        if not released.ready_for_sign_off:
            raise RefusalError(
                409,
                "the gates have not all passed",
                "Not every check is OK yet. See the checks above.",
            )
        try:
            result = finalize_sign_off(
                state.session,
                released,
                taxonomy=state.taxonomy,
                store=state.store,
                releases=state.releases,
                now=datetime.now(UTC),
                export_path=state.export_path,
                notes=[(n.row, n.message) for n in state.notes],
            )
        except ReviewError as exc:  # pragma: no cover (readiness was checked above)
            raise RefusalError(409, str(exc), review_message(exc)) from exc
        except ReleaseWriteError as exc:
            raise RefusalError(
                503,
                "release write failed",
                "The sign-off could not be saved. Check disk space and folder access, then retry.",
            ) from exc
        except SavedMappingsError as exc:
            # The stores refuse to overwrite a period's file (an earlier sign-off). Their
            # message names the path, which holds the client id, so a constant one goes out;
            # an unhandled error would reach uvicorn's error log with that path.
            raise RefusalError(
                409,
                "the release could not be saved: a file for this period exists",
                "This client and period were already signed off earlier. Nothing new was "
                "saved. Close this window; the earlier sign-off stands.",
            ) from exc
        state.signed = result
        record(state, "sign-off", "", old=None, new=None, note=None)
        if state.saves_to is not None:  # signed and written: nothing is left to continue
            try:
                state.saves_to.discard()
            except OSError as exc:  # the sign-off stands; the file is offered again next time
                log_failure("saved_review_not_removed", exc)
        workspace.forget_kept_engagement()  # signed: nothing waits on Home next time
        return sign_off_out(result)

    def export_again(state: AppState, signed: SignOffResult) -> SignOffOut:
        """The release is saved but its workbook is not: write it, nothing else."""
        result = retry_export(
            signed,
            state.session,
            release(state),  # the session is locked once signed, so this is the signed release
            taxonomy=state.taxonomy,
            notes=[(n.row, n.message) for n in state.notes],
        )
        state.signed = result
        record(state, "export", "", old=None, new=None, note=result.export_error)
        return sign_off_out(result)

    def sign_off_out(result: SignOffResult) -> SignOffOut:
        return SignOffOut(
            mappings_version=result.mappings_version,
            mappings_path=str(result.mappings_path),
            statements_path=str(result.statements_path),
            signoff_path=str(result.signoff_path),
            export_path=str(result.export_path) if result.export_path is not None else None,
            export_error=result.export_error,
        )

    @api.get("/workbook")
    def workbook() -> Response:
        """The signed statements as an Excel file, built in memory for the browser's download
        (increment 6, A1). Nothing is written to disk; before the sign-off there is nothing
        signed to download."""
        state = current()
        if state.signed is None:
            raise RefusalError(
                409,
                "not signed off",
                "Sign off first; the Excel file is built from the signed statements.",
            )
        released = release(state)  # the session is locked once signed: the signed release
        if released.statements is None:  # pragma: no cover (a signed release has statements)
            raise RefusalError(
                409, "no statements", "The statements are not available. Reload the page."
            )
        content = workbook_bytes(
            released.statements,
            state.taxonomy,
            state.session.decisions,
            notes=[(n.row, n.message) for n in state.notes],
            signoff=state.signed.signoff,
        )
        name = f"statements-{state.session.client_id}-{released.statements.period_end}.xlsx"
        return Response(
            content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @api.get("/run-summary")
    def run_summary() -> Response:
        """How the signed review went, as a small text file of counts and durations (increment
        7): the one thing about a client's review that may leave the firm. Built from an
        allow-list (``web/summary.py``); the file name is fixed and names no client."""
        state = current()
        if state.signed is None:
            raise RefusalError(
                409,
                "not signed off",
                "Sign off first; the run summary describes a finished review.",
            )
        made = collect(state, release(state), state.signed.signoff.signed_at)
        return Response(
            summary_text(made, get_settings().app_name),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="run-summary.txt"'},
        )

    def release_store() -> ReleaseStore | None:
        """Where signed periods are kept: the open review's store, else the workspace's."""
        return workspace.state.releases if workspace.state is not None else workspace.releases

    @api.get("/history")
    def history() -> tuple[ClientPeriodsOut, ...]:
        """The firm's clients and their signed periods (read-only); with or without an open
        review."""
        store = release_store()
        return signed_periods(store) if store is not None else ()

    @api.get("/home")
    def home() -> HomeOut:
        """The firm's home: every client with its latest signed period, the client signed
        off most recently first (read-only)."""
        store = release_store()
        if store is None:
            return HomeOut(clients=())
        return HomeOut(clients=home_clients(store), folder=str(store.root.resolve()))

    @api.get("/history/{client_id}/{period_end}/file")
    def history_file(client_id: str, period_end: str) -> Response:
        """ "Save a copy": one signed period as one engagement file, for the browser's
        download (ADR 0014). The name is generated from the client code and the period end
        the store has validated; nothing in the request names a path, and nothing is
        written. A period that does not read back as signed is not handed out."""
        store = release_store()
        try:
            found = engagement_file(store, client_id, period_end) if store is not None else None
        except SavedMappingsError as exc:
            log_failure("engagement_file_not_built", exc)
            raise RefusalError(409, "signed period unreadable", NOT_SAVED_AS_FILE) from exc
        if found is None:
            raise RefusalError(404, "no such signed period", NOT_FOUND)
        name, content = found
        return Response(
            content,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @api.post("/engagement-file")
    async def open_file(request: Request) -> OpenedOut:
        """ "Open an engagement file" on Home (ADR 0014): a signed period saved on another
        computer, sent as the raw body. It is untrusted input: the size is capped while it
        is read, then every part is checked (``review/package.py``) before anything is
        written under the private folder, and a period already here is never overwritten.
        Nothing in the request names a path, a client or a period: they come from the file,
        and only after its checks."""
        if request.headers.get("content-type", "").split(";")[0].strip() != UPLOAD_MEDIA_TYPE:
            raise RefusalError(
                415,
                "unsupported media type",
                "The file could not be received. Choose it again.",
            )
        store, at_home = workspace.releases, workspace.phase in (Phase.EMPTY, Phase.FAILED)
        open_here = workspace.engagement is not None
        if store is None or workspace.pipeline is None or not at_home or open_here:
            raise RefusalError(409, "not on Home", OPEN_FROM_HOME_MESSAGE)
        data = await _read_capped(request, package.MAX_FILE_BYTES)
        if data is None:
            raise RefusalError(413, "file too large", NOT_WHAT_IT_HOLDS)
        try:
            return await run_in_threadpool(open_engagement_file, store, data)
        except PackageError as exc:
            log_failure("engagement_file_refused", exc)
            raise RefusalError(422, f"refused: {exc.kind}", OPEN_REFUSALS[exc.kind]) from exc
        except DifferentPeriodHereError as exc:
            log_failure("engagement_file_refused", exc)
            raise RefusalError(
                409, "another version of this period is here", different_here(*exc.args)
            ) from exc
        except ReleaseStoreError as exc:  # could not be written, or another request won
            log_failure("engagement_file_not_kept", exc)
            raise RefusalError(503, "the period was not kept", FILE_NOT_KEPT_MESSAGE) from exc

    @api.get("/history/{client_id}/{period_end}")
    def history_period(client_id: str, period_end: str) -> ArchivedOut:
        """One signed period read back from the store, checked against its sign-off."""
        store = release_store()
        try:
            found = archived(store, client_id, period_end) if store is not None else None
        except ReleaseStoreError as exc:
            log_failure("signed_period_unreadable", exc)
            raise RefusalError(409, "signed period unreadable", UNREADABLE) from exc
        if found is None:
            raise RefusalError(404, "no such signed period", NOT_FOUND)
        return found

    @api.post("/ask")
    def ask(body: AskIn) -> AskOut:
        """A question about the figures (read-only). The review is read under its lock; the
        answer is worked out after the lock is released, so decisions are never held up by
        a slow AI. One question at a time."""
        state = current()
        if not state.asking.acquire(blocking=False):
            raise RefusalError(409, "a question is already being answered", BUSY)
        try:
            with state.lock:
                engagement = engagement_of(state)
                assistant = assistant_of(state)
            return ask_out(body.question, assistant.ask(body.question, engagement))
        finally:
            state.asking.release()

    @api.get("/ask/record")
    def ask_record() -> tuple[ActionOut, ...]:
        """Every step of every question asked in this review, with the program's own names:
        who acted, what was looked up, with what input and result, when, and any error."""
        return actions_out(current())

    @api.get("/events")
    def events() -> tuple[EventOut, ...]:
        state = current()
        return tuple(event_out(state, e) for e in state.events.all())

    @api.get("/metrics")
    def metrics() -> dict[str, Any]:
        """The agent run's metrics (``RunMetrics.to_dict``): counts, seconds, tokens, cost as
        text, ids. For the demo and for curl; the page does not read it (week plan B7)."""
        state = current()
        if state.metrics is None:
            raise RefusalError(
                404, "the agent did not run in this session", "No AI run in this review."
            )
        return state.metrics.to_dict()

    app.include_router(api)
    return app
