"""Where the review stands in this run of the server (increment 6).

One ``Workspace`` per run. It starts ``ready`` when ``auditor-ai serve FILE`` built the
session before the server came up, exactly as before; it starts ``empty`` when ``serve`` was
given no file, and the accountant uploads the trial balance from the start screen. The upload
runs the same pipeline as the command line (a ``Pipeline`` the CLI provides), off the request
thread, and reports progress in accounts: ``working`` with ``done`` of ``total``, then
``ready``, or ``failed`` with a message written for the accountant.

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
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from auditor_ai.config import get_settings
from auditor_ai.domain import MappingDecision
from auditor_ai.ingest import (
    ENGLISH,
    FRENCH_POINT,
    FRENCH_SPACE,
    IngestError,
    IngestNote,
    IngestResult,
)
from auditor_ai.mapping import ChartRules, MappingStore
from auditor_ai.mapping.saved import ClientId
from auditor_ai.observability import log_failure
from auditor_ai.observability.metrics import RunMetrics
from auditor_ai.review import ReleaseStore, ReviewSession, SignOffResult
from auditor_ai.review.progress import (
    FORMAT_VERSION,
    ProgressStore,
    SavedEvent,
    SavedReview,
    tb_digest,
)
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.events import EventLog
from auditor_ai.web.wording import plain_ingest_problem

EXTENSIONS: dict[str, str] = {"csv": ".csv", "xlsx": ".xlsx"}
"""What an uploaded file may be called, by its last extension; the temporary file takes
the value. ``.xlsm`` stays a command-line option: a macro workbook is not what a firm uploads."""

NUMBER_FORMAT_NAMES = (ENGLISH.name, FRENCH_SPACE.name, FRENCH_POINT.name)
DISPLAY_NAME_MAX = 80
Progress = Callable[[int, int], None]
"""``progress(done, total)``: accounts resolved so far, out of the accounts in the file."""

REFUSED_MESSAGE = (
    "The file could not be read as a trial balance. Fix the rows below in the export and "
    "choose the file again."
)
FAILED_MESSAGE = (
    "Something went wrong while preparing the review. Nothing was saved. Choose the file "
    "again; if it happens twice, ask for help."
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
    proposals: tuple[MappingDecision, ...] = field(init=False)
    """The suggestions as they stood when the review opened: what the saved file replays from."""

    def __post_init__(self) -> None:
        self.proposals = tuple(self.session.decisions)


class UploadForm(BaseModel):
    """What the start screen sends with the file: the per-file options of ``serve FILE``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file_name: Annotated[str, Field(min_length=1, max_length=1024)]
    entity: Annotated[str, Field(min_length=1, max_length=512)]
    period_start: date
    period_end: date
    currency: Annotated[str, Field(min_length=1, max_length=8)] | None = None
    client_id: ClientId
    reviewer: Annotated[str, Field(min_length=1, max_length=512)]
    number_format: str = ENGLISH.name
    encoding: Literal["utf-8", "cp1256"] = "utf-8"
    sheet: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    detect_parent_accounts: bool = True

    @field_validator("number_format")
    @classmethod
    def _known_format(cls, value: str) -> str:
        if value not in NUMBER_FORMAT_NAMES:
            raise ValueError(f"number_format must be one of {', '.join(NUMBER_FORMAT_NAMES)}")
        return value

    @property
    def extension(self) -> str | None:
        """``.csv`` or ``.xlsx`` from the name's last extension, or None when it is neither."""
        _, _, tail = self.file_name.lower().rpartition(".")
        return EXTENSIONS.get(tail)


class StatusOut(BaseModel):
    phase: Phase
    done: int
    total: int
    message: str
    problems: tuple[str, ...]
    file_name: str
    app_name: str


class Pipeline(Protocol):
    """The command line's pipeline, as the upload runs it."""

    def read(self, form: UploadForm, path: Path) -> IngestResult: ...

    def review(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Progress
    ) -> AppState: ...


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
            self.message, self.problems = "", ()
            self.file_name = file_name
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

    def status(self) -> StatusOut:
        with self.lock:
            return StatusOut(
                phase=self.phase,
                done=self.done,
                total=self.total,
                message=self.message,
                problems=self.problems,
                file_name=self.file_name,
                app_name=get_settings().app_name,
            )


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
    except IngestError as exc:
        workspace.fail(REFUSED_MESSAGE, [plain_ingest_problem(p) for p in exc.errors])
        log_failure("ingest_refused", exc)
        return False
    except Exception as exc:
        workspace.fail(FAILED_MESSAGE)
        log_failure("read_failed", exc, with_traceback=True)
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    threading.Thread(target=_review, args=(workspace, pipeline, form, result), daemon=True).start()
    return True


def _review(
    workspace: Workspace, pipeline: Pipeline, form: UploadForm, result: IngestResult
) -> None:
    try:
        state = pipeline.review(form, result, token=workspace.token, progress=workspace.progress)
        state.file_name = workspace.file_name
        state.saves_to = workspace.saves_to
        save_progress(state)  # before any decision: the suggestions took the AI minutes to make
    except Exception as exc:
        # Logged first: whoever sees ``failed`` may read the log at once (failure-matrix row 59).
        log_failure("review_failed", exc, with_traceback=True)
        workspace.fail(FAILED_MESSAGE)
        return
    workspace.finish(state)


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
