"""Review contracts: what the accountant decides, and the sign-off that releases a period.

A ``SignOff`` is the audit trail principle 3 asks for: who released the
statements, when, which mapping version they were built from, and a digest of
the statements themselves, so the signed figures can be checked later against
the stored copy. Year-over-year moves the accountant acknowledged are recorded
with it, because next period's reviewer may want to know what was accepted.

Like the saved mappings, a sign-off is a YAML file with quoted scalars, kept
under the private data folder and never overwritten.
"""

import hashlib
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from auditor_ai.domain.mapping import QuotedLineId
from auditor_ai.domain.text import QuotedDate, QuotedLabel, QuotedStr
from auditor_ai.mapping.saved import ApprovedAt, ClientId, Version
from auditor_ai.statements import FinancialStatements

Sha256 = Annotated[QuotedStr, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ReviewAction(StrEnum):
    """What the accountant can do with one flagged mapping."""

    APPROVE = "approve"
    """Accept the proposed line as it is."""
    CORRECT = "correct"
    """Map the account to another line; recorded as the reviewer's own decision."""
    REJECT = "reject"
    """Refuse the proposal and leave the account unmapped; release stays blocked."""
    SKIP = "skip"
    """Decide later; the mapping keeps its status and release stays blocked."""


def statements_digest(fs: FinancialStatements) -> str:
    """SHA-256 of the statements' canonical JSON: what the sign-off vouches for."""
    canonical = fs.model_dump_json()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SignOff(BaseModel):
    """The accountant's release of one period's statements."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1]
    client_id: ClientId
    period_start: QuotedDate
    period_end: QuotedDate
    signed_by: QuotedLabel
    signed_at: ApprovedAt
    mapping_version: Version
    """``ClientMappings.version`` of the set saved with this release."""
    statements_sha256: Sha256
    taxonomy_framework: QuotedStr
    taxonomy_version: QuotedLabel
    acknowledged_lines: tuple[QuotedLineId, ...] = ()
    """Year-over-year moves the accountant accepted before signing."""
    gates: tuple[QuotedStr, ...] = Field(min_length=1)
    """The gates that passed, by name; every gate must be here."""
