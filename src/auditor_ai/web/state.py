"""Where the review stands in this run of the server (increment 6).

One ``Workspace`` per run. It starts ``ready`` when ``auditor-ai serve FILE`` built the
session before the server came up, exactly as before; it starts ``empty`` when ``serve`` was
given no file. The accountant then opens an engagement from Home (``engagement``: one client
and one period, entered once, ADR 0013) and imports the trial balance inside it. The upload
runs the same pipeline as the command line (a ``Pipeline`` the CLI provides), off the request
thread, and reports progress in accounts: ``working`` with ``done`` of ``total``, then
``ready``, or ``failed`` with a message written for the accountant. Still one engagement at
a time (ADR 0010): one left open by an earlier run ``waiting()`` on Home until it is
continued or discarded.

The uploaded bytes go to a new private temporary folder under a generated name
(``upload.csv`` or ``upload.xlsx``), never under the name the browser sent, and the folder is
removed in a ``finally``. The file name is client data: only a cleaned display name is kept,
and nothing here logs it. The only log records go through ``observability.log_failure``,
which takes an event name and an exception and writes the exception's class and, for an
unexpected failure, the frames it passed through (file, line, function), never its text
(``review_failed: RuntimeError``); nothing under ``web/`` names the logger itself.
"""

import re
import shutil
import tempfile
import threading
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from auditor_ai.assistant import Coordinator
from auditor_ai.config import get_settings
from auditor_ai.domain import MappingDecision
from auditor_ai.domain.money import MINOR_UNITS
from auditor_ai.domain.text import Label
from auditor_ai.ingest import (
    ENGLISH,
    FRENCH_POINT,
    FRENCH_SPACE,
    BalanceSign,
    IngestError,
    IngestNote,
    IngestOptions,
    IngestResult,
)
from auditor_ai.ingest.content import Reading, prove
from auditor_ai.ingest.headers import FIELDS
from auditor_ai.ingest.layout import RememberedLayout
from auditor_ai.ingest.preview import describe_sheets, raw_sheets
from auditor_ai.ingest.reader import MAX_COLUMNS, MAX_ROWS
from auditor_ai.ingest.validate import answer_from
from auditor_ai.mapping import ChartRules, MappingStore
from auditor_ai.mapping.saved import ClientId
from auditor_ai.observability import log_failure
from auditor_ai.observability.metrics import RunMetrics
from auditor_ai.review import ReleaseStore, ReleaseStoreError, ReviewSession, SignOffResult
from auditor_ai.review.progress import (
    FORMAT_VERSION,
    ProgressStore,
    SavedEvent,
    SavedReview,
    SavedReviewError,
    apply_event,
    tb_digest,
)
from auditor_ai.statements import ReleaseResult
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.engagements import EngagementFileError, EngagementStore, OpenEngagement
from auditor_ai.web.events import EventLog, ReviewEvent
from auditor_ai.web.layouts import LAYOUTS_SUBDIR, LayoutStore
from auditor_ai.web.period import Period, sheet_periods, today
from auditor_ai.web.reading import ImportPreviewOut, ReadingOut, read_sheets, reading_out
from auditor_ai.web.wording import SETUP_MESSAGES, plain_problems

EXTENSIONS: dict[str, str] = {"csv": ".csv", "xlsx": ".xlsx", "xls": ".xls"}
"""What an uploaded file may be called, by its last extension; the temporary file takes
the value. ``.xlsm`` stays a command-line option: a macro workbook is not what a firm uploads."""

NUMBER_FORMATS = {fmt.name: fmt for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)}
NUMBER_FORMAT_NAMES = tuple(NUMBER_FORMATS)
Column = Annotated[int, Field(ge=0, lt=MAX_COLUMNS)]
"""A column of the file chosen on the import screen, counted from 0."""
DISPLAY_NAME_MAX = 80
Progress = Callable[[int, int], None]
"""``progress(done, total)``: accounts resolved so far, out of the accounts in the file."""

REFUSED_MESSAGE = (
    "The file could not be read as a trial balance. Fix the rows below in the export and "
    "choose the file again."
)
NOT_AS_APPROVED = (
    "The number of accounts or the totals read from the file are not the ones you approved. "
    "Nothing was imported. Check the file again."
)
FAILED_MESSAGE = (
    "Something went wrong while preparing the review. Nothing was saved. Choose the file "
    "again; if it happens twice, ask for help."
)
UNREADABLE_MESSAGE = (
    "The saved review could not be read, so it cannot be continued. It was set aside and "
    "nothing else was changed. Start the review again from the trial balance file."
)
STUCK_MESSAGE = (
    "The saved review could not be read, and its file could not be moved out of the way "
    "(another program may have it open). Nothing was deleted. Close this program and ask "
    "for help before starting a new review."
)
ENGAGEMENT_UNREADABLE_MESSAGE = (
    "The open engagement could not be read, so it cannot be continued. It was set aside and "
    "nothing else was changed. Create the engagement again."
)
ENGAGEMENT_STUCK_MESSAGE = (
    "The open engagement could not be read, and its file could not be moved out of the way "
    "(another program may have it open). Nothing was deleted. Close this program and ask "
    "for help before creating a new engagement."
)
NOT_OPENED_MESSAGE = (
    "The saved review could not be opened this time. Nothing was lost: every decision is "
    "still saved. Try again; if it happens twice, ask for help."
)
YOY_GATE = "yoy_changes"
WITHOUT_LAST_PERIOD = "without-last-period"
"""The audit event of a review the accountant chose to continue without last period's choices."""


class LastPeriodUnreadableError(Exception):
    """The client's saved choices of last period exist and cannot be read. Whether to go on
    without them is the accountant's decision; the default is to stop."""


def last_period_message(client_id: str) -> str:
    return (
        f"Last period's choices for client {client_id} could not be read. You can stop here "
        "and ask for help, or continue without them: every account is then checked as a new "
        "account."
    )


class Phase(StrEnum):
    EMPTY = "empty"
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass
class AppState:
    """Everything one served review needs, once the trial balance is read and proposed."""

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
    saves_to: ProgressStore | None = None
    """Where this review is saved after every accepted change (increment 7); None for a review
    started with the file on the command line, which is not saved as it goes."""
    last_lines: dict[str, str] | None = None
    """The line each account had in the client's last signed period, by code; None for a
    client with no saved period (or one continued without it)."""
    uploaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    """When the trial balance was handed over; the run summary measures from here."""
    unanswered: tuple[str, ...] = ()
    """Accounts the AI was asked about and gave no answer for; "Try again" asks about those
    of them that still have no decision (``missing_suggestions``)."""
    set_aside: tuple[str, ...] = ()
    """Accounts with a zero balance, set aside before the AI was asked (``zero_balance_codes``);
    the review shows them read-only and never asks for a decision on them."""
    assistant: Coordinator | None = None
    """Answers questions about this review's figures; made on the first question."""
    asking: threading.Lock = field(default_factory=threading.Lock)
    """Held while a question is answered: one at a time, so the remembered questions and the
    record of steps stay in order. Never held together with ``lock``."""
    proposals: tuple[MappingDecision, ...] = field(init=False)
    """The suggestions as they stood when the review opened: what the saved file replays from."""
    classify_seconds: int = field(init=False)
    """Seconds the AI spent on this review's suggestions (whole seconds, from the metrics)."""
    model: str = field(init=False)
    """The model that answered, as its server named it; empty when no AI ran."""

    def __post_init__(self) -> None:
        self.proposals = tuple(self.session.decisions)
        batches = self.metrics.batches if self.metrics is not None else ()
        self.classify_seconds = round(sum(batch.latency_s for batch in batches))
        self.model = batches[-1].model if batches else ""


class ImportForm(BaseModel):
    """What the page sends with the file: its name, how to read it, and the period confirmed
    on the import screen (ADR 0015). The client, the currency and the preparer are the open
    engagement's, never the request's (ADR 0013): a field of theirs sent here is an unknown
    field, and the form is refused."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file_name: Annotated[str, Field(min_length=1, max_length=1024)]
    number_format: str = ENGLISH.name
    encoding: Literal["utf-8", "cp1256"] = "utf-8"
    sheet: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    detect_parent_accounts: bool = True
    header_row: Annotated[int, Field(ge=1, le=MAX_ROWS)] | None = None
    """The row of the column titles and, below, the column of each field: what the accountant
    confirmed on the import screen. Absent when the file is sent without that screen; the
    titles are then recognised by the import itself, as on the command line."""
    col_code: Column | None = None
    col_name: Column | None = None
    col_debit: Column | None = None
    col_credit: Column | None = None
    col_balance: Column | None = None
    col_currency: Column | None = None
    balance_sign: BalanceSign | None = None
    period_from: Annotated[str, Field(max_length=40)] | None = None
    """The period as typed on the import screen; read and checked by ``period_for_import``.
    Absent when the file is sent without that screen: the engagement's own period is used."""
    period_to: Annotated[str, Field(max_length=40)] | None = None
    confirmed_currency: Annotated[str, Field(max_length=8)] | None = None
    """The currency as confirmed on the import screen; checked by ``currency_for_import``.
    Absent when the file is sent without that screen: the engagement's own is used."""
    summary_accounts: Annotated[str, Field(max_length=200_000)] | None = None
    """The accountant's answer about the rows that may be summary accounts (ADR 0019):
    ``all``, ``none``, or their codes separated by commas. Absent: not answered, and a file
    with such rows is refused."""
    approved_accounts: Annotated[int, Field(ge=0, le=MAX_ROWS)] | None = None
    """The number of accounts and the control totals the accountant saw and approved on the
    import screen. The import is refused when what it reads is anything else."""
    approved_total_debit: Annotated[str, Field(max_length=60)] | None = None
    approved_total_credit: Annotated[str, Field(max_length=60)] | None = None

    @field_validator("approved_total_debit", "approved_total_credit")
    @classmethod
    def _an_amount(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                finite = Decimal(value).is_finite()
            except ArithmeticError as exc:
                raise ValueError("an approved total is not an amount") from exc
            if not finite:
                raise ValueError("an approved total is not an amount")
        return value

    @property
    def columns(self) -> dict[str, int] | None:
        """Field to column, for the fields the import screen sent; None when it sent none."""
        chosen = {name: getattr(self, f"col_{name}") for name in FIELDS}
        return {name: column for name, column in chosen.items() if column is not None} or None

    @field_validator("number_format")
    @classmethod
    def _known_format(cls, value: str) -> str:
        if value not in NUMBER_FORMAT_NAMES:
            raise ValueError(f"number_format must be one of {', '.join(NUMBER_FORMAT_NAMES)}")
        return value

    @property
    def extension(self) -> str | None:
        """``.csv``, ``.xlsx`` or ``.xls`` from the name's last extension, or None for any other."""
        _, _, tail = self.file_name.lower().rpartition(".")
        return EXTENSIONS.get(tail)

    def for_engagement(
        self, engagement: OpenEngagement, period: Period, currency: str | None
    ) -> "UploadForm":
        """This file, imported into ``engagement`` for ``period`` in ``currency`` (None: the
        file's currency column): what the pipeline reads and reviews."""
        return UploadForm(
            **self.model_dump(),
            entity=engagement.entity,
            period_start=period[0],
            period_end=period[1],
            currency=currency,
            client_id=engagement.client_id,
            reviewer=engagement.prepared_by,
        )


class UploadForm(ImportForm):
    """One import as the pipeline runs it: the file's options and the engagement's details
    (the per-file options of ``serve FILE``)."""

    entity: Annotated[str, Field(min_length=1, max_length=512)]
    period_start: date
    period_end: date
    currency: Annotated[str, Field(min_length=1, max_length=8)] | None = None
    client_id: ClientId
    reviewer: Label
    """The same type as in the saved review: a name that file would refuse (an invisible or
    direction-changing character pasted with it) is refused here, before the AI is asked."""

    def ingest_options(self) -> IngestOptions:
        """These fields as the import reads them: the one place the form becomes options."""
        return IngestOptions(
            currency=self.currency,
            number_format=NUMBER_FORMATS[self.number_format],
            encoding=self.encoding,
            sheet=self.sheet,
            detect_parent_accounts=self.detect_parent_accounts,
            header_row=self.header_row,
            columns=self.columns,
            balance_sign=self.balance_sign,
            summary_accounts=answer_from(self.summary_accounts),
        )

    def not_as_approved(self, result: IngestResult) -> bool:
        """Whether the import read anything else than the accountant approved on the import
        screen: another number of accounts, or other totals. False when the screen sent none."""
        rows = result.trial_balance.rows
        if self.approved_accounts is not None and self.approved_accounts != len(rows):
            return True
        totals = (
            (self.approved_total_debit, sum((row.debit for row in rows), Decimal(0))),
            (self.approved_total_credit, sum((row.credit for row in rows), Decimal(0))),
        )
        return any(said is not None and Decimal(said) != read for said, read in totals)


class PreviewForm(BaseModel):
    """What the start screen sends with the file to look at it before importing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file_name: Annotated[str, Field(min_length=1, max_length=1024)]
    encoding: Literal["utf-8", "cp1256"] = "utf-8"
    number_format: str = ENGLISH.name
    """How the amounts are read while the columns are proven ("More options")."""
    detect_parent_accounts: bool = True

    @field_validator("number_format")
    @classmethod
    def _known_format(cls, value: str) -> str:
        if value not in NUMBER_FORMAT_NAMES:
            raise ValueError(f"number_format must be one of {', '.join(NUMBER_FORMAT_NAMES)}")
        return value

    @property
    def extension(self) -> str | None:
        _, _, tail = self.file_name.lower().rpartition(".")
        return EXTENSIONS.get(tail)


class SavedOut(BaseModel):
    """Which engagement was left open, as Home names it."""

    entity: str
    period_start: str | None
    period_end: str | None
    """None while the period is not set: it is confirmed when the trial balance is imported."""
    has_trial_balance: bool = True
    """False for an engagement created and left before any trial balance was imported."""


class OpenOut(BaseModel):
    """The engagement that is open in this run, as the page names it in the top bar."""

    client_id: str
    entity: str
    period_start: str | None
    period_end: str | None
    """None while the period is not set: it is confirmed when the trial balance is imported."""
    currency: str | None
    prepared_by: str


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def open_out(engagement: OpenEngagement | None) -> OpenOut | None:
    if engagement is None:
        return None
    return OpenOut(
        client_id=engagement.client_id,
        entity=engagement.entity,
        period_start=_iso(engagement.period_start),
        period_end=_iso(engagement.period_end),
        currency=engagement.currency,
        prepared_by=engagement.prepared_by,
    )


class ClientOut(BaseModel):
    """A client the firm has signed off before, as the start screen offers it."""

    client_id: str
    entity: str
    """The name on its latest signed statements; empty when they cannot be read."""
    period_end: str
    currency: str = ""
    """The currency of its latest signed statements; empty when they cannot be read."""


class StatusOut(BaseModel):
    phase: Phase
    done: int
    total: int
    message: str
    problems: tuple[str, ...]
    file_name: str
    app_name: str
    saved: SavedOut | None = None
    """The unfinished review the start screen offers to continue or discard, if any."""
    notice: str = ""
    """What the start screen must say first (a saved review that could not be read)."""
    clients: tuple[ClientOut, ...] = ()
    """Clients signed off before, for the start screen; empty while a review is open."""
    can_continue_without_last_period: bool = False
    """The upload stopped because last period's choices could not be read, and is waiting for
    the accountant: stop (the default) or continue without them."""
    setup: tuple[str, ...] = ()
    """What is missing on this computer before a trial balance can be reviewed (the AI program
    not answering, the AI not downloaded, the private folder not writable), as sentences."""
    engagement: OpenOut | None = None
    """The engagement that is open in this run; None on Home."""
    has_home: bool = False
    """Whether this run has a Home to go back to (not when the file came with the command)."""
    prepared_by: str = ""
    """The name last typed under "Prepared by" on this computer, to fill in next time."""


def known_clients(releases: ReleaseStore) -> tuple[ClientOut, ...]:
    """Every client with a signed period, with the name and the date of its latest one. A
    client whose latest statements cannot be read is listed by its code alone: the list is a
    convenience, and the review itself says what is wrong with the file."""
    found = []
    for client_id in releases.clients():
        period = releases.periods(client_id)[-1]
        try:
            statements = releases.load(client_id, period).statements
            entity, currency = statements.entity, statements.currency
        except ReleaseStoreError:
            entity = currency = ""
        found.append(
            ClientOut(
                client_id=client_id,
                entity=entity,
                period_end=period.isoformat(),
                currency=currency,
            )
        )
    return tuple(found)


class Pipeline(Protocol):
    """The command line's pipeline, as the upload runs it."""

    def read(self, form: UploadForm, path: Path) -> IngestResult: ...

    def review(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Progress
    ) -> AppState: ...

    def resume(self, saved: SavedReview, *, token: str) -> AppState:
        """The saved review as it was when it opened; the caller re-applies its events."""
        ...

    def review_without_last_period(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Progress
    ) -> AppState:
        """As ``review``, without the client's saved choices (they could not be read)."""
        ...

    def suggest_again(self, state: AppState, *, progress: Progress) -> None:
        """Ask the AI again about ``missing_suggestions(state)`` only, and add what it answers
        to the review. An account that has a decision is never touched."""
        ...


def display_name(raw: str) -> str:
    """The short, clean name the page shows: the part after the last separator, without
    control or format characters, at most ``DISPLAY_NAME_MAX`` characters."""
    tail = re.split(r"[\\/:]", raw)[-1]
    cleaned = "".join(ch for ch in tail if unicodedata.category(ch) not in ("Cc", "Cf")).strip()
    if len(cleaned) > DISPLAY_NAME_MAX:  # shorten the stem, keep the extension visible
        stem, dot, ext = cleaned.rpartition(".")
        keep = DISPLAY_NAME_MAX - len(dot + ext) - 1
        cleaned = f"{stem[:keep]}…{dot}{ext}" if dot and keep > 0 else cleaned[:DISPLAY_NAME_MAX]
    return cleaned or "trial balance"


@dataclass
class Workspace:
    """The one review of this run and the phase it is in. Every transition holds the lock."""

    token: str
    pipeline: Pipeline | None = None
    """How an upload becomes a session; None when the session came with the file argument."""
    phase: Phase = Phase.EMPTY
    state: AppState | None = None
    done: int = 0
    total: int = 0
    message: str = ""
    problems: tuple[str, ...] = ()
    file_name: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)
    saves_to: ProgressStore | None = None
    """Where an uploaded review is saved as it goes; None when nothing is saved."""
    notice: str = ""
    """What the start screen says first, until the next review starts."""
    signed_off: int = 0
    """Reviews signed off and then left for a new one, in this run of the program."""
    releases: ReleaseStore | None = None
    """Where signed periods are kept: the clients the start screen offers."""
    pending: tuple[UploadForm, IngestResult] | None = None
    """An upload that stopped on unreadable last-period choices, kept until the accountant
    decides (continue without them) or starts again."""
    claimed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    """When the upload in hand arrived."""
    setup: Callable[[], Sequence[str]] | None = None
    """Asks this computer what is missing (kinds of ``wording.SETUP_MESSAGES``); asked each
    time the start screen is shown, never while a review is open."""
    engagements: EngagementStore | None = None
    """Where the open engagement is kept between two runs; None when nothing is kept."""
    engagement: OpenEngagement | None = None
    """The engagement that is open in this run, with or without a trial balance; None on
    Home, and for a review started with the file argument."""

    @property
    def layouts(self) -> LayoutStore | None:
        """The client import layouts confirmed earlier, beside the open engagement's file."""
        if self.engagements is None:
            return None
        return LayoutStore(self.engagements.folder / LAYOUTS_SUBDIR)

    def remembered_layouts(self) -> dict[str, RememberedLayout]:
        """The open engagement's client's confirmed layouts; empty when there are none."""
        if self.layouts is None or self.engagement is None:
            return {}
        return self.layouts.load(self.engagement.client_id)

    @classmethod
    def ready(cls, state: AppState) -> "Workspace":
        """``serve FILE``: the session exists before the server starts."""
        return cls(token=state.token, phase=Phase.READY, state=state, file_name=state.file_name)

    def claim(self, file_name: str) -> bool:
        """Take the workspace for one upload; False when a review is being built or exists."""
        with self.lock:
            if self.pipeline is None or self.phase not in (Phase.EMPTY, Phase.FAILED):
                return False
            self.phase = Phase.WORKING
            self.done = self.total = 0
            self.message, self.problems, self.notice = "", (), ""
            self.file_name = file_name
            self.pending = None
            self.claimed_at = datetime.now(UTC)
            return True

    def ask_about_last_period(self, form: UploadForm, result: IngestResult) -> None:
        """Stop (the default) and keep the upload: the accountant may continue without the
        choices of last period that could not be read."""
        self.fail(last_period_message(form.client_id))
        with self.lock:
            self.pending = (form, result)

    def take_pending(self) -> tuple[UploadForm, IngestResult] | None:
        """The upload waiting for the accountant's choice, handed out once; the workspace is
        then working again. None when nothing waits."""
        with self.lock:
            pending, self.pending = self.pending, None
            if pending is not None:
                self.phase = Phase.WORKING
                self.done = self.total = 0
                self.message = ""
            return pending

    def open_engagement(self, engagement: OpenEngagement) -> bool:
        """Open a new engagement, before any file is imported, and keep it on the disk so it
        is still open after a restart. False when this run cannot open one now: an engagement
        is already open or waiting on Home (one at a time), or a file is being prepared.
        Raises ``OSError`` when it cannot be written; nothing is open then."""
        if self.waiting() is not None:
            return False
        with self.lock:
            free = self.phase in (Phase.EMPTY, Phase.FAILED) and self.engagement is None
            if self.pipeline is None or not free:
                return False
            if self.engagements is not None:
                self.engagements.save(engagement)
                self.engagements.remember_preparer(engagement.prepared_by)
            self.phase, self.state, self.pending = Phase.EMPTY, None, None
            self.message, self.problems, self.notice, self.file_name = "", (), "", ""
            self.engagement = engagement
            return True

    def keep_period(self, start: date, end: date, currency: str | None = None) -> None:
        """The period and the currency confirmed on the import screen become the open
        engagement's, on the disk too, once its file is read. A currency of None (the file's
        currency column) leaves the engagement's as it is. A write that fails is logged by
        its class: the review about to be saved holds the same period and speaks for itself."""
        with self.lock:
            engagement = self.engagement
            if engagement is None:
                return
            update: dict[str, object] = {"period_start": start, "period_end": end}
            if currency is not None:
                update["currency"] = currency
            if all(getattr(engagement, key) == value for key, value in update.items()):
                return
            self.engagement = engagement.model_copy(update=update)
            if self.engagements is None:
                return
            try:
                self.engagements.save(self.engagement)
            except OSError as exc:
                log_failure("open_engagement_not_saved", exc)

    def waiting(self) -> OpenEngagement | None:
        """The engagement an earlier run left open, which Home offers to continue or discard;
        None when there is none or when one is open in this run. A review in progress speaks
        for its own engagement (it is what would be signed); the engagement's file adds the
        currency entered for it, and stands alone while no trial balance is imported."""
        return self._waiting()[0]

    def _waiting(self) -> tuple[OpenEngagement | None, bool]:
        """The waiting engagement, and whether a trial balance was imported in it."""
        if self.engagement is not None or self.phase not in (Phase.EMPTY, Phase.FAILED):
            return None, False
        kept = self._kept_engagement()
        saved = self.unfinished()
        if saved is None:
            return kept, False
        review = OpenEngagement.from_review(saved)
        if kept is not None and kept.same_engagement(review):
            return OpenEngagement.from_review(saved, kept.currency), True
        return review, True

    def _kept_engagement(self) -> OpenEngagement | None:
        """The engagement's own file, read; one that cannot be read is moved aside and said."""
        store = self.engagements
        if store is None or not store.exists():
            return None
        try:
            return store.load()
        except EngagementFileError as exc:
            log_failure("open_engagement_unreadable", exc)
            try:
                store.set_aside(datetime.now(UTC))
            except OSError as stuck:
                log_failure("open_engagement_not_moved", stuck)
                self.back_to_start(ENGAGEMENT_STUCK_MESSAGE)
                return None
            self.back_to_start(ENGAGEMENT_UNREADABLE_MESSAGE)
            return None

    def enter(self, engagement: OpenEngagement) -> bool:
        """Make the waiting engagement the open one of this run. False without a Home."""
        with self.lock:
            if self.pipeline is None:
                return False
            self.engagement = engagement
            return True

    def close(self) -> bool:
        """Leave the open, unsigned engagement and go back to Home: it stays on this computer
        exactly as it is (every decision is already saved) and waits there to be continued
        or discarded. False when there is nothing to leave this way: no engagement is open,
        a file is being prepared, or the review is signed (``start_over`` leaves that one)."""
        with self.lock:
            state = self.state
            busy = self.phase is Phase.WORKING
            signed = state is not None and state.signed is not None
            unsaved = state is not None and state.saves_to is None
            if self.pipeline is None or self.engagement is None or busy or signed or unsaved:
                return False
            self.phase, self.state, self.engagement, self.pending = Phase.EMPTY, None, None, None
            self.done = self.total = 0
            self.message, self.problems, self.notice, self.file_name = "", (), "", ""
            return True

    def replace_trial_balance(self) -> bool:
        """Throw away the review of the trial balance in hand, with every decision made on
        it, and keep the engagement open with its details, ready for another file. Only
        before the sign-off, and only for an engagement opened from Home. The caller has
        asked the accountant first. False when there is nothing to replace this way."""
        state = self.state
        if state is None:
            return False
        with state.lock, self.lock:  # no decision may land while the review is thrown away
            replaceable = self.phase is Phase.READY and self.state is state
            if self.pipeline is None or self.engagement is None or not replaceable:
                return False
            if state.signed is not None:
                return False
            if self.engagements is not None:  # a review of the previous version had no file
                self.engagements.save(self.engagement)
            state.saves_to = None  # a request still holding this review writes nothing more
            if self.saves_to is not None:
                self.saves_to.discard()
            self.phase, self.state, self.pending = Phase.EMPTY, None, None
            self.done = self.total = 0
            self.message, self.problems, self.notice, self.file_name = "", (), "", ""
            return True

    def forget_kept_engagement(self) -> None:
        """After the sign-off: the engagement is finished, so nothing waits on Home next
        time. A file that cannot be removed is logged by its class; the sign-off stands."""
        if self.engagements is None:
            return
        try:
            self.engagements.discard()
        except OSError as exc:
            log_failure("open_engagement_not_removed", exc)

    def unfinished(self) -> SavedReview | None:
        """The saved review waiting to be continued, when no review is open. One that cannot be
        read is never half-loaded: it is moved aside and the notice says so."""
        store = self.saves_to
        if store is None or self.phase not in (Phase.EMPTY, Phase.FAILED) or not store.exists():
            return None
        try:
            return store.load()
        except SavedReviewError as exc:
            self.set_aside(store, exc)
            return None

    def set_aside(self, store: ProgressStore, exc: SavedReviewError) -> None:
        """The saved review cannot be used: log the class and the place (nothing from the
        file), move the file aside inside the private folder, and say so on the start screen."""
        log_failure("saved_review_unreadable", exc, with_traceback=True)
        try:
            store.set_aside(datetime.now(UTC))
        except OSError as stuck:  # locked by another program: say so, by class only in the log
            log_failure("saved_review_not_moved", stuck)
            self.back_to_start(STUCK_MESSAGE)
            return
        self.back_to_start(UNREADABLE_MESSAGE)

    def back_to_start(self, notice: str) -> None:
        with self.lock:
            self.phase = Phase.EMPTY
            self.state = None
            self.notice = notice

    def pause(self) -> AppState | None:
        """Take the open, unsigned review out of reach while the AI is asked again: the
        workspace is working, and the review routes answer 409 until ``finish``. None when no
        such review is open."""
        with self.lock:
            state = self.state
            if self.phase is not Phase.READY or state is None or state.signed is not None:
                return None
            self.phase = Phase.WORKING
            self.done = self.total = 0
            return state

    def start_over(self) -> bool:
        """After a sign-off: forget the review and go back to the start screen, for the next
        trial balance (increment 7). False while the review is not signed off, and for a review
        started with the file argument, which has no start screen. Nothing of the review stays
        in the workspace: its files are already on disk, and the next one starts from empty."""
        with self.lock:
            state = self.state
            signed = self.phase is Phase.READY and state is not None and state.signed is not None
            if self.pipeline is None or not signed:
                return False
            self.signed_off += 1
            self.phase, self.state, self.engagement = Phase.EMPTY, None, None
            self.done = self.total = 0
            self.message, self.problems, self.notice, self.file_name = "", (), "", ""
            return True

    def discard_saved(self) -> bool:
        """Delete the engagement waiting on Home: its review in progress and its own file.
        False when there is none to discard here (an engagement open in this run is left for
        Home first)."""
        with self.lock:
            store, kept = self.saves_to, self.engagements
            waiting = self.phase in (Phase.EMPTY, Phase.FAILED) and self.engagement is None
            review = store is not None and store.exists()
            engagement = kept is not None and kept.exists()
            if not waiting or not (review or engagement):
                return False
            if store is not None:
                store.discard()
            if kept is not None:
                kept.discard()
            self.notice = ""
            return True

    def progress(self, done: int, total: int) -> None:
        with self.lock:
            self.done, self.total = done, total

    def finish(self, state: AppState) -> None:
        with self.lock:
            self.state = state
            self.phase = Phase.READY
            self.done = self.total

    def fail(self, message: str, problems: Sequence[str] = ()) -> None:
        with self.lock:
            self.phase = Phase.FAILED
            self.state = None
            self.message = message
            self.problems = tuple(problems)
            self.pending = None

    def status(self) -> StatusOut:
        saved, with_file = self._waiting()
        releases = self.releases
        at_start = self.phase in (Phase.EMPTY, Phase.FAILED)
        clients = known_clients(releases) if at_start and releases is not None else ()
        # A saved review is offered first: continuing it asks the AI nothing, so a computer
        # that is not ready for a new review must not hide the work already done.
        setup = self.setup if at_start and saved is None else None
        missing = setup() if setup is not None else ()
        prepared_by = self.engagements.preparer() if self.engagements is not None else ""
        with self.lock:
            return StatusOut(
                phase=self.phase,
                done=self.done,
                total=self.total,
                message=self.message,
                problems=self.problems,
                file_name=self.file_name,
                app_name=get_settings().app_name,
                saved=None
                if saved is None
                else SavedOut(
                    entity=saved.entity,
                    period_start=_iso(saved.period_start),
                    period_end=_iso(saved.period_end),
                    has_trial_balance=with_file,
                ),
                notice=self.notice,
                clients=clients,
                can_continue_without_last_period=self.pending is not None,
                setup=tuple(SETUP_MESSAGES[kind] for kind in missing),
                engagement=open_out(self.engagement),
                has_home=self.pipeline is not None,
                prepared_by=prepared_by,
            )


def preview_upload(  # noqa: PLR0913 (the file, how to read it, and what the client has)
    extension: str,
    data: bytes,
    encoding: str,
    remembered: Mapping[str, RememberedLayout] | None = None,
    *,
    file_name: str = "",
    expected: Period | None = None,
    signed_ends: Sequence[date] = (),
    number_format: str = ENGLISH.name,
    detect_parent_accounts: bool = True,
    expected_currency: str | None = None,
    last_currency: str | None = None,
) -> ImportPreviewOut:
    """What the file holds, for the import screen: the bytes go to a private temporary file
    under a generated name, are described by the same safe reader as the import, and the
    folder is removed whatever happens. Nothing is kept and the workspace is not touched.
    Each worksheet comes with the period the file says it is for (``web/period.py``):
    ``file_name`` is the name the accountant chose, ``expected`` the period the engagement
    already has, ``signed_ends`` the client's signed period ends. Each worksheet also comes
    with what its columns were read as and whether the figures proved it, and its currency
    (``web/reading.py``): ``expected_currency`` is the engagement's, ``last_currency`` the
    client's last signed period's.
    Raises ``IngestError`` when the file cannot be read."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-"))
    try:
        path = folder / f"upload{extension}"
        path.write_bytes(data)
        workbook, raw = raw_sheets(path, encoding)
        described = describe_sheets(workbook, raw, remembered)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    periods = sheet_periods(
        raw, described, file_name, expected=expected, signed_ends=signed_ends, now=today()
    )
    readings, currencies, chosen = read_sheets(
        raw,
        described,
        number_format=NUMBER_FORMATS[number_format],
        detect_parent_accounts=detect_parent_accounts,
        expected_currency=expected_currency,
        last_currency=last_currency,
    )
    return ImportPreviewOut(
        **periods.model_dump(),
        readings=readings,
        currencies=currencies,
        chosen=chosen,
        known_currencies=tuple(sorted(MINOR_UNITS)),
    )


NO_SUCH_WORKSHEET = "The worksheet chosen is not in this file. Choose the file again."
COLUMNS_INCOMPLETE = (
    "These columns cannot be read as a trial balance. Choose the row of the titles, the code, "
    "the name and the amounts."
)


def check_columns(
    extension: str, data: bytes, form: ImportForm, currency: str | None
) -> ReadingOut:
    """The worksheet read with the columns the accountant chose on the import screen, by the
    unchanged loader, as the import will read it: the accounts, the control totals and the
    rows that may be summary accounts, before anything is imported (ADR 0019, decision 6;
    finding F-04). ``currency`` is the import's own (``currency_for_import``): None when the
    file's currency column gives each row its own. A balance column beside the columns
    chosen that differs from them refuses the check, row by row, as the import will.
    The bytes go to a private temporary folder, removed whatever happens; nothing is kept.
    Raises ``IngestError`` when the file cannot be read."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-"))
    try:
        path = folder / f"upload{extension}"
        path.write_bytes(data)
        _, raw = raw_sheets(path, form.encoding)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    named = [sheet for sheet in raw if form.sheet is None or sheet.name == form.sheet]
    if len(named) != 1:
        return ReadingOut(
            header_row=form.header_row, columns=None, proven=False, questions=(NO_SUCH_WORKSHEET,)
        )
    reading = prove(
        named[0],
        Reading(header_row=form.header_row, columns=form.columns),
        number_format=NUMBER_FORMATS[form.number_format],
        currency=currency,
        balance_sign=form.balance_sign,
        detect_parent_accounts=form.detect_parent_accounts,
        summary_accounts=answer_from(form.summary_accounts),
        accept_balance_difference=False,  # a balance column that differs is said, never hidden
        column_currency=currency,  # a currency column must hold the import's currency
    )
    if not (reading.proven or reading.summary or reading.errors or reading.questions):
        reading = Reading(
            header_row=form.header_row, columns=form.columns, questions=(COLUMNS_INCOMPLETE,)
        )
    return reading_out(reading, named[0].name or None)


def read_upload(workspace: Workspace, form: UploadForm, extension: str, data: bytes) -> bool:
    """Write the bytes to a private temporary file, read them as a trial balance with the
    unchanged ingest, and start the review thread. True when the review is being built; False
    when the file was refused or could not be read, and the workspace is then ``failed`` with
    the message (and the ingest problems, row by row) the start screen shows.

    Runs off the event loop (the caller uses a worker thread); the temporary folder is removed
    whatever happens. ``claim`` must have succeeded first.
    """
    pipeline = workspace.pipeline
    if pipeline is None:  # pragma: no cover (claim refuses a workspace without a pipeline)
        raise RuntimeError("no pipeline")
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-"))
    try:
        path = folder / f"upload{extension}"
        path.write_bytes(data)
        result = pipeline.read(form, path)
        if form.not_as_approved(result):
            workspace.fail(REFUSED_MESSAGE, (NOT_AS_APPROVED,))
            return False
    except IngestError as exc:
        workspace.fail(REFUSED_MESSAGE, plain_problems(exc.errors, exc.sheet))
        log_failure("ingest_refused", exc)
        return False
    except Exception as exc:
        workspace.fail(FAILED_MESSAGE)
        log_failure("read_failed", exc, with_traceback=True)
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    _remember_layout(workspace, form, result)
    workspace.keep_period(form.period_start, form.period_end, form.currency)
    threading.Thread(target=_review, args=(workspace, pipeline, form, result), daemon=True).start()
    return True


def _remember_layout(workspace: Workspace, form: UploadForm, result: IngestResult) -> None:
    """Keep the columns the accountant confirmed for this client's next import. Only a
    choice made on the import screen is kept; a write that fails loses the pre-fill only."""
    store, columns = workspace.layouts, form.columns
    if store is None or columns is None or form.header_row is None or result.layout_key is None:
        return
    try:
        layout = RememberedLayout(
            header_row=form.header_row, columns=columns, balance_sign=form.balance_sign
        )
        store.remember(form.client_id, result.layout_key, layout)
    except (OSError, ValueError) as exc:
        log_failure("layout_not_saved", exc)


def review_without_last_period(workspace: Workspace) -> bool:
    """The accountant chose to go on without last period's choices: build the review from the
    upload that was kept. False when no upload is waiting."""
    pending, pipeline = workspace.take_pending(), workspace.pipeline
    if pending is None or pipeline is None:
        return False
    threading.Thread(
        target=_review,
        args=(workspace, pipeline, *pending),
        kwargs={"last_period": False},
        daemon=True,
    ).start()
    return True


def _review(
    workspace: Workspace,
    pipeline: Pipeline,
    form: UploadForm,
    result: IngestResult,
    *,
    last_period: bool = True,
) -> None:
    try:
        build = pipeline.review if last_period else pipeline.review_without_last_period
        state = build(form, result, token=workspace.token, progress=workspace.progress)
        state.file_name = workspace.file_name
        state.saves_to = workspace.saves_to
        state.uploaded_at = workspace.claimed_at
        if not last_period:  # the accountant's choice is part of the audit trail
            now, who = datetime.now(UTC), state.session.reviewer
            state.events.append(ReviewEvent(now, who, WITHOUT_LAST_PERIOD, "", None, None, None))
        save_progress(state)  # before any decision: the suggestions took the AI minutes to make
    except LastPeriodUnreadableError as exc:
        # The class of what broke underneath, never its text: the path names the client.
        log_failure("last_period_unreadable", exc.__cause__ or exc)
        workspace.ask_about_last_period(form, result)
        return
    except Exception as exc:
        # Logged first: whoever sees ``failed`` may read the log at once (failure-matrix row 59).
        log_failure("review_failed", exc, with_traceback=True)
        workspace.fail(FAILED_MESSAGE)
        return
    workspace.finish(state)


def missing_suggestions(state: AppState) -> list[str]:
    """The accounts the AI gave no answer for and that still have no decision: what the page
    counts and what "Try again" asks about. An account the accountant has decided since is
    not among them."""
    decided = {decision.account.code for decision in state.session.decisions}
    return [code for code in state.unanswered if code not in decided]


def suggest_again(workspace: Workspace) -> bool:
    """Ask the AI again about the accounts it left without an answer, off the request thread,
    with the same "done of total" progress as an upload. False when no unsigned review is
    open or its pipeline cannot ask."""
    pipeline = workspace.pipeline
    state = workspace.pause() if pipeline is not None else None  # never paused for nothing
    if pipeline is None or state is None:
        return False
    workspace.progress(0, len(missing_suggestions(state)))  # "0 of 9" before the first answer
    threading.Thread(target=_suggest_again, args=(workspace, pipeline, state), daemon=True).start()
    return True


def _suggest_again(workspace: Workspace, pipeline: Pipeline, state: AppState) -> None:
    """The review comes back whatever happens: with the new suggestions, or as it was."""
    try:
        pipeline.suggest_again(state, progress=workspace.progress)
        now, who = datetime.now(UTC), state.session.reviewer
        state.events.append(ReviewEvent(now, who, "retry", "", None, None, None))
        save_progress(state)
    except Exception as exc:
        log_failure("retry_failed", exc, with_traceback=True)
    workspace.finish(state)


def release(state: AppState) -> ReleaseResult:
    """The session's release, remembering every large change since last year it lists, so an
    acknowledged one keeps its text on the page."""
    released = state.session.release()
    for result in released.report.failures:
        if result.gate == YOY_GATE:  # every detail of a failed yoy gate is "line: ..."
            for detail in result.details:
                state.move_details[detail.partition(":")[0]] = detail
    return released


def continue_saved(workspace: Workspace) -> bool:
    """Open the saved review again: the suggestions as it opened, then every recorded action
    re-applied through the session, in order, as the live review applied it. True when the
    review is open. False when there was none, when the file could not be used (it is then
    moved aside), or when something else failed (the file then stays): the notice says which.
    The review is in the workspace only once every action has applied: never half-loaded."""
    saved, pipeline, store = workspace.unfinished(), workspace.pipeline, workspace.saves_to
    if saved is None or pipeline is None or store is None or not workspace.claim(saved.file_name):
        return False
    try:
        state = pipeline.resume(saved, token=workspace.token)
        state.saves_to = store
        state.uploaded_at, state.classify_seconds = saved.uploaded_at, saved.classify_seconds
        state.model, state.unanswered = saved.model, saved.unanswered
        for event in saved.events:
            if event.action == "acknowledge":
                release(state)  # as on the page: a change is listed before it is acknowledged
            apply_event(state.session, event)
            state.events.append(ReviewEvent(**event.model_dump()))
        state.events.append(
            ReviewEvent(datetime.now(UTC), state.session.reviewer, "resume", "", None, None, None)
        )
        save_progress(state)
    except SavedReviewError as exc:
        workspace.set_aside(store, exc)
        return False
    except Exception as exc:
        log_failure("resume_failed", exc, with_traceback=True)
        workspace.back_to_start(NOT_OPENED_MESSAGE)
        return False
    workspace.finish(state)
    return True


def continue_engagement(workspace: Workspace) -> bool:
    """Home's "Continue": open the engagement that was left open. With a review in progress
    it is opened as ``continue_saved`` opens it; with no trial balance yet the engagement is
    simply open again, ready for the import. False when nothing waits or the review could not
    be opened (the notice then says why)."""
    engagement = workspace.waiting()
    if engagement is None:
        return False
    if workspace.unfinished() is not None and not continue_saved(workspace):
        return False
    return workspace.enter(engagement)


class NotSavedError(Exception):
    """The review could not be written to the disk; the decision stands in memory only."""


def snapshot(state: AppState) -> SavedReview:
    """The review as the saved file holds it: the opening suggestions and the audit trail."""
    session = state.session
    return SavedReview(
        format_version=FORMAT_VERSION,
        tb_sha256=tb_digest(session.tb),
        client_id=session.client_id,
        reviewer=session.reviewer,
        file_name=state.file_name,
        tb=session.tb,
        proposals=state.proposals,
        abstained=session.abstained,
        notes=tuple((note.row, note.message) for note in state.notes),
        events=tuple(SavedEvent(**asdict(event)) for event in state.events.all()),
        propose_summary=state.propose_summary,
        agent_ran=state.agent_ran,
        saved_found=state.saved_found,
        uploaded_at=state.uploaded_at,
        classify_seconds=state.classify_seconds,
        model=state.model,
        unanswered=state.unanswered,
    )


def save_progress(state: AppState) -> None:
    """Write the review as it stands, when this review is saved as it goes. A failure is
    logged by its class (a path may name the client) and raised as ``NotSavedError``."""
    if state.saves_to is None:
        return
    try:
        state.saves_to.save(snapshot(state))
    except OSError as exc:
        log_failure("save_failed", exc)
        raise NotSavedError from exc
