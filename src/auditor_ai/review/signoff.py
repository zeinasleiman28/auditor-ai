"""The saving half of a sign-off, shared by the terminal and the browser (increment 5).

Once every gate has passed and the accountant has confirmed, exactly these things
happen, in this order: the final mappings are saved for next period, the sign-off
record is built, the statements and the sign-off are written to the release store,
and the signed workbook is exported when a path was given. Both review screens call
this one function, so neither can write a file the other would not.

The release is signed as soon as the mappings and the release pair are on disk. The
export comes last and is the one step that may fail without undoing anything (a
missing folder, a workbook open in Excel, a full disk): the result then carries
``export_error`` and ``retry_export`` writes the workbook later from the same saved
sign-off, touching none of the three saved files (Codex audit, item 3).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from auditor_ai.mapping import Approval, MappingStore, save_final_mappings
from auditor_ai.review.models import SignOff
from auditor_ai.review.session import ReviewError, ReviewSession
from auditor_ai.review.store import ReleaseStore
from auditor_ai.statements import FinancialStatements, ReleaseResult
from auditor_ai.taxonomy import Taxonomy


@dataclass(frozen=True)
class SignOffResult:
    """What a sign-off wrote, for the screen to show."""

    mappings_version: str
    mappings_path: Path
    statements_path: Path
    signoff_path: Path
    export_path: Path | None
    signoff: SignOff
    """The record as saved; ``retry_export`` writes the workbook from it."""
    export_error: str | None = None
    """Why the workbook was not written (the operator's path and the OS reason), or None."""


def finalize_sign_off(  # noqa: PLR0913 (the stores and the clock are injected; keyword-only)
    session: ReviewSession,
    released: ReleaseResult,
    *,
    taxonomy: Taxonomy,
    store: MappingStore,
    releases: ReleaseStore,
    now: datetime,
    export_path: Path | None = None,
    notes: Sequence[tuple[int | None, str]] = (),
) -> SignOffResult:
    """Save the mappings, the statements and the sign-off; export when asked.

    Raises ``ReviewError`` before anything is written when the gates have not all passed.
    A failed export does not raise: the release is saved and ``export_error`` says why.
    """
    if released.statements is None:
        raise ReviewError("cannot sign off: the gates have not all passed")
    approval = Approval.model_validate({"by": session.reviewer, "at": now.isoformat()})
    mappings = save_final_mappings(
        session.decisions, session.tb, session.client_id, taxonomy, approval
    )
    signoff = session.sign_off(released, mappings, now)
    mappings_path = store.save(mappings)
    statements_path, signoff_path = releases.save(released.statements, signoff)
    result = SignOffResult(
        mappings_version=mappings.version,
        mappings_path=mappings_path,
        statements_path=statements_path,
        signoff_path=signoff_path,
        export_path=export_path,
        signoff=signoff,
    )
    return _export(result, released.statements, session, taxonomy=taxonomy, notes=notes)


def retry_export(
    result: SignOffResult,
    session: ReviewSession,
    released: ReleaseResult,
    *,
    taxonomy: Taxonomy,
    notes: Sequence[tuple[int | None, str]] = (),
) -> SignOffResult:
    """Write the workbook again after a failed export; nothing else is written.

    Without a failure to retry the result comes back unchanged. ``released`` must be the
    release that was signed: the session is locked once signed, so its release is.
    """
    if result.export_error is None:
        return result
    if released.statements is None:
        raise ReviewError("cannot export: the release has no statements")
    return _export(result, released.statements, session, taxonomy=taxonomy, notes=notes)


def _export(
    result: SignOffResult,
    fs: FinancialStatements,
    session: ReviewSession,
    *,
    taxonomy: Taxonomy,
    notes: Sequence[tuple[int | None, str]],
) -> SignOffResult:
    if result.export_path is None:
        return result
    # Imported here: the exporter imports review.models, and this module is part
    # of the review package, so a top-level import would be a cycle.
    from auditor_ai.export import export_excel  # noqa: PLC0415

    try:
        export_excel(
            fs, taxonomy, session.decisions, result.export_path, notes=notes, signoff=result.signoff
        )
    except OSError as exc:  # the release is saved; the workbook can be written later
        reason = exc.strerror or str(exc)
        return replace(result, export_error=f"{result.export_path}: {reason}")
    return replace(result, export_error=None)
