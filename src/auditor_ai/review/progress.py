"""A review in progress, saved as it goes, so a closed window loses nothing (increment 7).

One JSON file under the private data folder::

    <private_data_dir>/review-in-progress.json

It holds what is needed to open the review again and nothing else: the trial balance as it
was read, the suggestions as they stood when the review opened, and everything the accountant
has done since, in order. It does **not** hold the current decisions. Opening the file
re-applies each recorded action through the same ``ReviewSession`` methods the live review
used (``apply_event``), so a file cannot put a review in a state the accountant's actions
could not have produced.

The file holds client data: it lives only under the gitignored private folder, nothing here
logs, and every error message is a constant that echoes no value.

What protects it:

* **Atomic writes.** The file is written next to its final name, flushed to the disk and
  moved into place with ``os.replace``, which swaps the file in one step: a crash or a power
  cut leaves the old file or the new one, never half a file.
* **Strict loading.** JSON is validated through the frozen domain types: an unknown format
  version, an extra field, a float amount or an unbalanced trial balance fails.
* **The hash.** ``tb_sha256`` is recomputed from the loaded trial balance and must match.
* **Suggestions untouched.** A suggestion may not arrive already approved (unless it was the
  reviewer's own hand mapping), rejected, or accepted automatically while it still carries a
  reason to check: only a recorded action may finalise an account.
* **Never half-loaded.** A file that fails any check raises ``SavedReviewError`` before a
  session exists; the caller moves it aside (``set_aside``), it is not deleted.
"""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus, TrialBalance
from auditor_ai.domain.mapping import LineId
from auditor_ai.domain.text import AccountCode, Label, Rationale
from auditor_ai.mapping.saved import ClientId
from auditor_ai.review.models import ReviewAction, Sha256
from auditor_ai.review.session import ReviewError, ReviewSession

FORMAT_VERSION: Final = 1
FILE_NAME = "review-in-progress.json"

DECISIONS: Final = {
    "approve": ReviewAction.APPROVE,
    "group-approve": ReviewAction.APPROVE,
    "reject": ReviewAction.REJECT,
}
"""Recorded actions that decide one account, and the session action each one re-applies."""
NO_EFFECT: Final = frozenset({"skip", "resume", "without-last-period", "retry"})
"""Recorded actions that are part of the audit trail and change no decision."""


class SavedReviewError(ValueError):
    """The saved review is missing, unreadable, or does not hold together."""


def tb_digest(tb: TrialBalance) -> str:
    """SHA-256 of the trial balance's canonical JSON: which file this review belongs to."""
    return hashlib.sha256(tb.model_dump_json().encode("utf-8")).hexdigest()


class SavedEvent(BaseModel):
    """One thing the accountant did, as the audit trail records it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    at: AwareDatetime
    who: Label
    action: Label
    code: Annotated[str, Field(max_length=64)]
    """The account, or empty for an action on a line (an acknowledged change) or the review."""
    old_line_id: LineId | None
    new_line_id: LineId | None
    note: Annotated[str, Field(max_length=1000)] | None


class SavedReview(BaseModel):
    """Everything needed to open an unfinished review again."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format_version: Literal[1]
    tb_sha256: Sha256
    client_id: ClientId
    reviewer: Label
    file_name: Label
    tb: TrialBalance
    proposals: tuple[MappingDecision, ...]
    """The suggestions as they stood when the review opened, before any decision."""
    abstained: dict[AccountCode, Rationale]
    notes: tuple[tuple[int | None, str], ...]
    """The ingest notes (row, message), shown to the reviewer and written to the workbook."""
    events: tuple[SavedEvent, ...]
    propose_summary: str
    agent_ran: bool
    saved_found: bool
    uploaded_at: AwareDatetime
    classify_seconds: Annotated[int, Field(ge=0)]
    model: Annotated[str, Field(max_length=200)]
    """When the file was handed over, the seconds the AI spent and the model that answered:
    the three facts of the run summary that the decisions do not hold."""
    unanswered: tuple[AccountCode, ...] = ()
    """Accounts the AI was asked about and gave no answer for (its program stopped, was too
    slow or sent something unusable): what "Try again" asks about."""

    @model_validator(mode="after")
    def _check_hash(self) -> Self:
        if tb_digest(self.tb) != self.tb_sha256:
            raise ValueError("the trial balance does not match its hash")
        return self

    @model_validator(mode="after")
    def _check_suggestions_untouched(self) -> Self:
        for position, decision in enumerate(self.proposals):
            by_hand = decision.source is MappingSource.HUMAN
            if (
                decision.status is MappingStatus.REJECTED
                or (decision.status is MappingStatus.APPROVED and not by_hand)
                or (decision.status is MappingStatus.AUTO_PASSED and decision.flags)
            ):
                raise ValueError(
                    f"suggestion {position} carries a status only a recorded action may give"
                )
        return self


def apply_event(session: ReviewSession, event: SavedEvent) -> None:
    """Re-apply one recorded action through the session, exactly as the live review did."""
    try:
        if event.action in DECISIONS:
            session.apply(event.code, DECISIONS[event.action])
        elif event.action == "correct":
            session.correct(event.code, event.new_line_id or "", event.note or "")
        elif event.action == "acknowledge":
            session.acknowledge(event.new_line_id or "")
        elif event.action not in NO_EFFECT:
            raise SavedReviewError("the saved review holds an action a review never records")
    except ReviewError as exc:
        raise SavedReviewError("an action of the saved review cannot be applied") from exc


@dataclass(frozen=True)
class ProgressStore:
    """The one file an unfinished review is saved to."""

    path: Path

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ProgressStore":
        s = settings or get_settings()
        return cls(path=s.private_data_dir / FILE_NAME)

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, saved: SavedReview) -> None:
        """Write the whole review to a temporary file beside the final one, flush it to the
        disk, then move it into place in one step."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(saved.model_dump_json(indent=1) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load(self) -> SavedReview:
        """The saved review, validated as a whole, or ``SavedReviewError``."""
        try:
            return SavedReview.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # unreadable, not text, not JSON, or invalid
            raise SavedReviewError("the saved review cannot be read") from exc

    def discard(self) -> None:
        self.path.unlink(missing_ok=True)

    def set_aside(self, now: datetime) -> Path:
        """Move a file that cannot be read out of the way, inside the same private folder."""
        kept = self.path.with_name(f"{self.path.stem}.unreadable-{now:%Y%m%dT%H%M%S}.json")
        os.replace(self.path, kept)
        return kept
