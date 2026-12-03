"""The FastAPI application: JSON routes over one ``ReviewSession`` (ADR 0007).

Every ``/api`` route is behind one guard: the per-run token in ``X-Review-Token``
(compared with ``secrets.compare_digest``; 401 with an empty body otherwise) and the
``Origin`` header, which must be the server's own origin when present (403
otherwise; a request without one is a same-origin fetch from an older browser).
Every response carries the security headers; every ``/api`` response is
``Cache-Control: no-store``. Amounts travel only as the strings of ``AmountView``.

The review session owns calculations and mapping changes. Signed releases
are written through ``finalize_sign_off``.
Nothing here logs: account codes appear in paths, so the access log is off (server.py).
"""

import secrets
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from auditor_ai.config import get_settings
from auditor_ai.export.statement_workbook import statement_workbook
from auditor_ai.ingest import IngestNote
from auditor_ai.mapping import ChartRules, MappingStore, SavedMappingsError
from auditor_ai.mapping.factory import make_ai_review_client
from auditor_ai.mapping.llm import LLMError
from auditor_ai.mapping.overrides import BalanceSheetSection
from auditor_ai.observability.metrics import RunMetrics
from auditor_ai.review import (
    ReleaseStore,
    ReviewAction,
    ReviewError,
    ReviewSession,
    SignOffResult,
    finalize_sign_off,
    retry_export,
)
from auditor_ai.review.assistant import (
    MappingProposal,
    ask_assistant,
    review_context,
    validate_proposals,
)
from auditor_ai.statements import FinancialStatements, ReleaseResult
from auditor_ai.statements.categories import CATEGORIES, AccountClassification, CategoryTotal
from auditor_ai.statements.presentation import MappingProgress, MappingSummary, StatementView
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.events import EventLog, ReviewEvent
from auditor_ai.web.queue import (
    QueueRow,
    QueueStatus,
    build_queue,
    counts,
    empty_queue_reason,
    line_options,
    sort_rows,
)

if TYPE_CHECKING:
    from auditor_ai.web.auth import ReviewAccess

TOKEN_HEADER = "X-Review-Token"  # noqa: S105 (a header name, not a secret)
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
YOY_GATE = "yoy_changes"
STATIC = resources.files("auditor_ai.web") / "static"
ASSETS = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}
"""The only two files ``/static/{name}`` serves; anything else is 404 (no path traversal)."""


@dataclass
class AppState:
    """Everything one served review needs; one process serves one state."""

    session: ReviewSession
    rules: ChartRules
    taxonomy: Taxonomy
    store: MappingStore
    releases: ReleaseStore
    events: EventLog
    token: str
    file_name: str
    notes: tuple[IngestNote, ...]
    export_path: Path | None
    propose_summary: str
    signed: SignOffResult | None = None
    move_details: dict[str, str] = field(default_factory=dict)
    """Year-over-year moves seen so far, by line id, so acknowledged ones keep their text."""
    metrics: RunMetrics | None = None
    """The agent run that proposed this session's mappings; None when the agent did not run."""
    agent_ran: bool = False
    saved_found: bool = False
    """Whether the agent ran and whether saved mappings existed: the empty queue says why."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    """Held for the whole of every mutating request (decision, bulk, acknowledge, sign-off).

    The handlers are plain ``def``, so FastAPI runs them in a thread pool; without the lock a
    correction could land between the sign-off's gates and its save, and the saved mappings
    would not describe the signed statements (Codex audit, item 2).
    """
    ai_lock: threading.Lock = field(default_factory=threading.Lock)
    """Serialize AI turns without blocking ordinary mapping and statement reads."""
    ai_history: list[dict[str, str]] = field(default_factory=list)
    """Temporary conversation context; discarded when this local review process exits."""
    ai_proposals: dict[str, MappingProposal] = field(default_factory=dict)
    """Unapplied mapping suggestions that the reviewer may explicitly accept."""
    access: "ReviewAccess | None" = None
    """With sign-in on (ADR 0009): only the uploader, while a member of the firm, gets in."""


# --- Wire models (amounts are strings; nothing here is a number but counts and confidence) ---


class AmountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    currency: str
    debit: str
    credit: str
    closing: str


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
    classification: AccountClassification
    mapping: MappingSummary


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    who: str
    action: str
    code: str
    old_line_id: str | None
    new_line_id: str | None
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
    mapping_progress: MappingProgress
    signed: bool
    empty_reason: str | None
    """Why no account has a proposal (and what to do), or None once anything was proposed."""


class QueueOut(BaseModel):
    rows: tuple[RowOut, ...]


class AccountOut(BaseModel):
    row: RowOut
    events: tuple[EventOut, ...]
    notes_count: int


class LineOptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    line_id: str
    title: str
    violates: tuple[str, ...]
    sections: tuple[BalanceSheetSection, ...]
    default_section: BalanceSheetSection | None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "correct", "skip", "reset"]
    line_id: str | None = None
    subcategory: Annotated[str, Field(max_length=512)] | None = None
    section: BalanceSheetSection | None = None
    note: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class StatementTotalsOut(BaseModel):
    category_totals: tuple[CategoryTotal, ...]
    detailed_draft: FinancialStatements | None


class DecisionOut(StatementTotalsOut):
    mapping_progress: MappingProgress
    row: RowOut
    counts: dict[str, int]
    warnings: tuple[str, ...] = ()
    """Chart-rule violations a correction overrode; the rationale records them too."""


class AIReviewStatusOut(BaseModel):
    available: bool
    model: str
    message: str | None = None
    context_scope: str


class AIReviewChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent: Literal[True]
    message: Annotated[str, Field(min_length=1, max_length=2000)]


class AIReviewProposalOut(BaseModel):
    proposal_id: str
    account_code: str
    account_name: str
    category_id: str
    category: str
    subcategory: str | None
    section: BalanceSheetSection | None
    reason: str


class AIReviewChatOut(BaseModel):
    answer: str
    follow_up_questions: tuple[str, ...]
    mapping_proposals: tuple[AIReviewProposalOut, ...]


class BulkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codes: list[str]
    action: Literal["approve", "reject"]


class BulkOut(StatementTotalsOut):
    mapping_progress: MappingProgress
    applied: int
    counts: dict[str, int]


class GateOut(BaseModel):
    gate: str
    passed: bool
    details: tuple[str, ...]


class MoveOut(BaseModel):
    line_id: str
    detail: str
    acknowledged: bool


class ReleaseOut(BaseModel):
    gates: tuple[GateOut, ...]
    moves: tuple[MoveOut, ...]
    ready: bool
    signed: bool
    category_totals: tuple[CategoryTotal, ...]


class AcknowledgeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str


class SignOffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: str
    confirm: bool


class SignOffOut(BaseModel):
    mappings_version: str
    mappings_path: str
    statements_path: str
    signoff_path: str
    export_path: str | None
    export_error: str | None
    """Set when the release is saved but the workbook was not written; posting the sign-off
    again retries the export alone."""


# --- The application -------------------------------------------------------------------------


class _UnauthorizedError(Exception):
    """A missing or wrong token: 401 with an empty body, by design."""


def create_app(state: AppState) -> FastAPI:  # noqa: PLR0915 (one closure per route)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(_UnauthorizedError)
    async def unauthorized(request: Request, exc: _UnauthorizedError) -> Response:
        return Response(status_code=401)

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
        given = request.headers.get(TOKEN_HEADER, "")
        if not secrets.compare_digest(given.encode("utf-8"), state.token.encode("utf-8")):
            raise _UnauthorizedError
        origin = request.headers.get("origin")
        own = "http://" + request.headers.get("host", "")  # the server's own origin
        if origin is not None and origin != own:
            raise HTTPException(403, "forbidden origin")
        if state.access is not None:
            state.access.check(request)

    api = APIRouter(prefix="/api", dependencies=[Depends(guard)])

    # --- helpers over the session (never over the domain directly) ---

    def rows(*, include_dormant: bool = False) -> list[QueueRow]:
        return sort_rows(build_queue(state.session, state.rules, include_dormant=include_dormant))

    def row_for(code: str) -> QueueRow:
        for row in rows(include_dormant=True):
            if row.code == code:
                return row
        raise HTTPException(404, "unknown account")

    def tally() -> dict[str, int]:
        return {status.value: n for status, n in counts(rows()).items()}

    def not_signed() -> None:
        if state.signed is not None:
            raise HTTPException(409, "already signed off")

    def record(action: str, code: str, old: str | None, new: str | None, note: str | None) -> None:
        state.events.append(
            ReviewEvent(datetime.now(UTC), state.session.reviewer, action, code, old, new, note)
        )

    def current_line(code: str) -> str | None:
        override = state.session.overrides.get(code)
        if override is not None and override.target is not None:
            return override.target
        return next(
            (d.target_line_id for d in state.session.decisions if d.account.code == code), None
        )

    def release() -> ReleaseResult:
        released = state.session.release()
        for result in released.report.failures:
            if result.gate == YOY_GATE:  # every detail of a failed yoy gate is "line: ..."
                for detail in result.details:
                    state.move_details[detail.partition(":")[0]] = detail
        return released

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
        return Response(
            (STATIC / name).read_text(encoding="utf-8"),
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )

    # --- routes ---

    @api.get("/engagement")
    def engagement() -> EngagementOut:
        with state.lock:
            tb = state.session.tb
            return EngagementOut(
                entity=tb.entity,
                period_start=tb.period_start.isoformat(),
                period_end=tb.period_end.isoformat(),
                currencies=tuple(sorted({r.currency for r in tb.rows})),
                client_id=state.session.client_id,
                reviewer=state.session.reviewer,
                file_name=state.file_name,
                counts=tally(),
                propose_summary=state.propose_summary,
                mapping_progress=state.session.statement_review().progress,
                signed=state.signed is not None,
                empty_reason=empty_queue_reason(
                    rows(), agent_ran=state.agent_ran, saved_found=state.saved_found
                ),
            )

    @api.get("/queue")
    def queue(include_dormant: bool = False) -> QueueOut:
        with state.lock:
            return QueueOut(
                rows=tuple(RowOut.model_validate(r) for r in rows(include_dormant=include_dormant))
            )

    def visible_statements() -> StatementView:
        review = state.session.statement_review()
        view = review.view()
        if view is None:
            progress = review.progress
            detail = "Finish mapping the remaining accounts."
            if progress.complete == progress.required and progress.placement_pending:
                detail = "Choose a statement section for the remaining accounts."
            raise HTTPException(409, progress.blocker or detail)
        return view

    @api.get("/statements")
    def statements() -> StatementView:
        with state.lock:
            return visible_statements()

    @api.get("/statements/export")
    def export_statements() -> Response:
        with state.lock:
            view = visible_statements()
            tb = state.session.tb
        payload = statement_workbook(
            view, entity=tb.entity, period_start=tb.period_start, period_end=tb.period_end
        )
        filename = f"Financial statements - {tb.period_end.isoformat()}.xlsx"
        return Response(
            payload,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    @api.get("/statement-totals")
    def statement_totals() -> StatementTotalsOut:
        with state.lock:
            return StatementTotalsOut(
                category_totals=state.session.category_totals(),
                detailed_draft=state.session.draft_statements(),
            )

    @api.get("/ai-review/status")
    def ai_review_status() -> AIReviewStatusOut:
        settings = get_settings()
        message = None
        key_configured = settings.llm_api_key is not None and bool(
            settings.llm_api_key.get_secret_value().strip()
        )
        if not key_configured:
            message = "Add AUDITOR_AI_LLM_API_KEY to .env, then restart the app."
        elif not settings.cloud_llm_enabled:
            message = "Set AUDITOR_AI_CLOUD_LLM_ENABLED=true in .env, then restart the app."
        return AIReviewStatusOut(
            available=message is None,
            model=settings.ai_review_model,
            message=message,
            context_scope=(
                "When you choose Start AI Review, up to 200 active account codes, names, "
                "debit/credit balances, mappings and warning text, the reporting period, "
                "deterministic totals, and your chat messages are sent to Anthropic. The "
                "workbook file, company name, file name and reviewer name are not sent. "
                "Chat history stays in memory and is discarded when the app closes."
            ),
        )

    @api.post("/ai-review/chat")
    def ai_review_chat(body: AIReviewChatIn) -> AIReviewChatOut:
        settings = get_settings()
        if (
            settings.llm_api_key is None
            or not settings.llm_api_key.get_secret_value().strip()
            or not settings.cloud_llm_enabled
        ):
            raise HTTPException(503, "Claude is not configured. Check .env and restart the app.")
        with state.ai_lock:
            with state.lock:
                context = review_context(state.session)
                history = list(state.ai_history)
            try:
                answer = ask_assistant(
                    make_ai_review_client(settings),
                    context=context,
                    history=history,
                    message=body.message,
                )
            except LLMError as exc:
                raise HTTPException(
                    502,
                    f"Claude could not answer ({exc.kind.value}). No mapping was changed.",
                ) from exc
            except ValueError as exc:
                raise HTTPException(
                    502, "Claude returned an unreadable answer. No mapping was changed."
                ) from exc

            with state.lock:
                valid = validate_proposals(state.session, answer.mapping_proposals)
                state.ai_history.extend(
                    [
                        {"role": "user", "content": body.message},
                        {"role": "assistant", "content": answer.answer},
                    ]
                )
                state.ai_history = state.ai_history[-12:]
                visible_proposals = []
                for proposal in valid:
                    proposal_id = secrets.token_urlsafe(9)
                    state.ai_proposals[proposal_id] = proposal
                    account = next(
                        row
                        for row in state.session.tb.rows
                        if row.account_code == proposal.account_code
                    )
                    visible_proposals.append(
                        AIReviewProposalOut(
                            proposal_id=proposal_id,
                            account_code=proposal.account_code,
                            account_name=account.account_name,
                            category_id=proposal.category_id,
                            category=CATEGORIES[proposal.category_id].title,
                            subcategory=proposal.subcategory,
                            section=proposal.section,
                            reason=proposal.reason,
                        )
                    )
                return AIReviewChatOut(
                    answer=answer.answer,
                    follow_up_questions=tuple(answer.follow_up_questions),
                    mapping_proposals=tuple(visible_proposals),
                )

    @api.post("/ai-review/apply/{proposal_id}")
    def ai_review_apply(proposal_id: str) -> DecisionOut:
        with state.lock:
            not_signed()
            proposal = state.ai_proposals.get(proposal_id)
            if proposal is None:
                raise HTTPException(404, "This suggestion has expired. Ask AI Review again.")
            old = current_line(proposal.account_code)
            note = f"AI Review suggestion accepted by {state.session.reviewer}: {proposal.reason}"
            try:
                warnings = state.session.correct(
                    proposal.account_code,
                    proposal.category_id,
                    note,
                    subcategory=proposal.subcategory,
                    section=proposal.section,
                )
            except ReviewError as exc:
                raise HTTPException(400, str(exc)) from exc
            state.ai_proposals.pop(proposal_id, None)
            state.session.acknowledged.clear()
            state.move_details.clear()
            record(
                "AI mapping applied",
                proposal.account_code,
                old,
                current_line(proposal.account_code),
                proposal.reason,
            )
            return DecisionOut(
                row=RowOut.model_validate(row_for(proposal.account_code)),
                mapping_progress=state.session.statement_review().progress,
                counts=tally(),
                warnings=tuple(warnings),
                category_totals=state.session.category_totals(),
                detailed_draft=state.session.draft_statements(),
            )

    @api.get("/accounts/{code}")
    def account(code: str) -> AccountOut:
        with state.lock:
            return AccountOut(
                row=RowOut.model_validate(row_for(code)),
                events=tuple(EventOut.model_validate(e) for e in state.events.for_code(code)),
                notes_count=len(state.notes),
            )

    @api.get("/accounts/{code}/lines")
    def lines(code: str, q: str = "", include_categories: bool = False) -> list[LineOptionOut]:
        with state.lock:
            row_for(code)
            return [
                LineOptionOut.model_validate(o)
                for o in line_options(
                    state.session, state.rules, code, q, include_categories=include_categories
                )
            ]

    @api.post("/accounts/{code}/decision")
    def decide(code: str, body: DecisionIn) -> DecisionOut:
        with state.lock:
            not_signed()
            row_for(code)
            old = current_line(code)
            try:
                if body.action == "correct":
                    if body.line_id is None or body.note is None:
                        raise HTTPException(422, "a correction needs a line_id and a note")
                    warnings = state.session.correct(
                        code,
                        body.line_id,
                        body.note,
                        subcategory=body.subcategory,
                        section=body.section,
                    )
                elif body.action == "reset":
                    state.session.reset_mapping(code)
                    warnings = []
                else:
                    warnings = state.session.apply(code, ReviewAction(body.action))
            except ReviewError as exc:
                raise HTTPException(400, str(exc)) from exc
            if body.action in ("correct", "reset"):
                state.session.acknowledged.clear()
                state.move_details.clear()
            record(body.action, code, old, current_line(code), body.note)
            return DecisionOut(
                row=RowOut.model_validate(row_for(code)),
                mapping_progress=state.session.statement_review().progress,
                counts=tally(),
                warnings=tuple(warnings),
                category_totals=state.session.category_totals(),
                detailed_draft=state.session.draft_statements(),
            )

    @api.post("/decisions/bulk")
    def bulk(body: BulkIn) -> BulkOut:
        with state.lock:
            not_signed()
            known = {r.code for r in rows()}
            proposed = {d.account.code for d in state.session.decisions}
            codes = list(dict.fromkeys(body.codes))  # a repeated code is applied once
            bad = sorted(c for c in codes if c not in known or c not in proposed)
            if bad:
                raise HTTPException(400, f"no proposal for: {', '.join(bad)}")
            for code in codes:
                old = current_line(code)
                try:
                    state.session.apply(code, ReviewAction(body.action))
                except ReviewError as exc:  # pragma: no cover (every code was checked above)
                    raise HTTPException(400, str(exc)) from exc
                record(body.action, code, old, current_line(code), None)
            return BulkOut(
                applied=len(codes),
                mapping_progress=state.session.statement_review().progress,
                counts=tally(),
                category_totals=state.session.category_totals(),
                detailed_draft=state.session.draft_statements(),
            )

    @api.get("/release")
    def release_view() -> ReleaseOut:
        with state.lock:
            return release_snapshot()

    def release_snapshot() -> ReleaseOut:
        released = release()
        pending = {
            d.partition(":")[0]
            for r in released.report.results
            if r.gate == YOY_GATE and not r.passed
            for d in r.details
        }
        return ReleaseOut(
            gates=tuple(
                GateOut(gate=r.gate, passed=r.passed, details=r.details)
                for r in released.report.results
            ),
            moves=tuple(
                MoveOut(line_id=line_id, detail=detail, acknowledged=line_id not in pending)
                for line_id, detail in state.move_details.items()
            ),
            ready=released.ready_for_sign_off,
            signed=state.signed is not None,
            category_totals=state.session.category_totals(),
        )

    @api.post("/release/acknowledge")
    def acknowledge(body: AcknowledgeIn) -> ReleaseOut:
        with state.lock:
            not_signed()
            try:
                state.session.acknowledge(body.line_id)
            except ReviewError as exc:
                raise HTTPException(400, str(exc)) from exc
            record("acknowledge", "", body.line_id, body.line_id, None)
            return release_snapshot()

    @api.post("/sign-off")
    def sign_off(body: SignOffIn) -> SignOffOut:
        with state.lock:
            return sign_off_locked(body)

    def sign_off_locked(body: SignOffIn) -> SignOffOut:
        if not body.confirm:
            raise HTTPException(422, "confirm must be true")
        if body.reviewer != state.session.reviewer:
            raise HTTPException(403, "the reviewer's name does not match this session")
        if state.signed is not None and state.signed.export_error is not None:
            return export_again(state.signed)
        not_signed()
        released = release()
        if not released.ready_for_sign_off:
            raise HTTPException(409, "the gates have not all passed")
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
            raise HTTPException(409, str(exc)) from exc
        except SavedMappingsError as exc:
            # The stores refuse to overwrite a period's file (an earlier sign-off). Their
            # message names the path, which holds the client id, so a constant one goes out;
            # an unhandled error would reach uvicorn's error log with that path.
            raise HTTPException(
                409, "the release could not be saved: a file for this period exists"
            ) from exc
        state.signed = result
        record("sign-off", "", None, None, None)
        return sign_off_out(result)

    def export_again(signed: SignOffResult) -> SignOffOut:
        """The release is saved but its workbook is not: write it, nothing else."""
        result = retry_export(
            signed,
            state.session,
            release(),  # the session is locked once signed, so this is the signed release
            taxonomy=state.taxonomy,
            notes=[(n.row, n.message) for n in state.notes],
        )
        state.signed = result
        record("export", "", None, None, result.export_error)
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

    @api.get("/events")
    def events() -> tuple[EventOut, ...]:
        return tuple(EventOut.model_validate(e) for e in state.events.all())

    @api.get("/metrics")
    def metrics() -> dict[str, Any]:
        """The agent run's metrics (``RunMetrics.to_dict``): counts, seconds, tokens, cost as
        text, ids. For the demo and for curl; the page does not read it (week plan B7)."""
        if state.metrics is None:
            raise HTTPException(404, "the agent did not run in this session")
        return state.metrics.to_dict()

    app.include_router(api)
    return app
