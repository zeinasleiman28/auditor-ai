"""Mapping contracts: an account assigned to a statement line.

A ``MappingDecision`` carries no amounts. The LLM may *propose* one, but all
arithmetic happens later in deterministic code (design principle 1).
"""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from auditor_ai.domain.text import AccountCode, Label, Rationale


class MappingSource(StrEnum):
    """Who produced the decision."""

    RULE = "rule"
    AGENT = "agent"
    HUMAN = "human"


class MappingStatus(StrEnum):
    """Review state. Nothing is final until a human approves it (principle 3)."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"


LineId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]*$", max_length=128)]
"""A taxonomy line identifier, e.g. ``sofp.assets.current.cash``."""

Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False, strict=True)]
"""A score in [0, 1]. Not money, so ``float`` is acceptable here."""


class AccountRef(BaseModel):
    """Identifies a TB account. ``code`` is preferred; ``name`` is always kept for review."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: AccountCode | None = None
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
