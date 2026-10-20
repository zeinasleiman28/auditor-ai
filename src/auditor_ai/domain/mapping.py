"""Mapping contracts: an account assigned to a statement line.

A ``MappingDecision`` carries no amounts. The LLM may *propose* one, but all
arithmetic happens later in deterministic code (design principle 1).
"""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from auditor_ai.domain.text import AccountCode, Label, Rationale, quoted


class MappingSource(StrEnum):
    """Who produced the decision."""

    RULE = "rule"
    AGENT = "agent"
    HUMAN = "human"
    PRIOR_YEAR = "prior_year"  # an approved mapping saved from an earlier period


class MappingStatus(StrEnum):
    """Review state.

    ``PROPOSED`` is untriaged and blocks release. Triage moves it to
    ``AUTO_PASSED`` (confident, no flags) or ``NEEDS_REVIEW``; only a human
    sets ``APPROVED`` or ``REJECTED``. Statements are still released only
    after an accountant signs off (principle 3).
    """

    PROPOSED = "proposed"
    NEEDS_REVIEW = "needs_review"
    AUTO_PASSED = "auto_passed"
    APPROVED = "approved"
    REJECTED = "rejected"


FINAL_STATUSES = frozenset({MappingStatus.AUTO_PASSED, MappingStatus.APPROVED})
"""Statuses that let a mapping count towards release (gate ``mappings_final``)."""


LineId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]*$", max_length=128)]
"""A taxonomy line identifier, e.g. ``sofp.assets.current.cash``."""

QuotedLineId = Annotated[LineId, BeforeValidator(quoted)]
"""A ``LineId`` that must be written as a quoted string in YAML."""

Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False, strict=True)]
"""A score in [0, 1]. Not money, so ``float`` is acceptable here."""


class AccountRef(BaseModel):
    """Identifies a TB account by code; ``name`` is kept for the reviewer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: AccountCode
    name: Label


class MappingDecision(BaseModel):
    """A proposed or reviewed assignment of one account to one statement line."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account: AccountRef
    target_line_id: LineId
    confidence: Confidence
    rationale: Rationale
    source: MappingSource
    status: MappingStatus = MappingStatus.PROPOSED
    flags: tuple[Rationale, ...] = ()
    """Why the decision needs review (rule violations, low confidence, ...)."""
