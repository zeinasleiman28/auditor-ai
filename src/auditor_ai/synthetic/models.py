"""The ground-truth contract for one synthetic fixture.

A truth file is YAML. YAML guesses scalar types, which is exactly what this
project refuses to do with money: ``0401`` becomes the integer 401, ``1.10``
becomes the float ``1.1`` and ``2025-01-01`` becomes a date. So every account
code, line id, date, amount and free text must be a *quoted* string; anything
else is rejected with a message naming the type YAML produced. ``confidence``
is the one plain number, because it is a score, not money.
"""

import re
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from auditor_ai.domain.mapping import Confidence, QuotedLineId
from auditor_ai.domain.money import Currency
from auditor_ai.domain.text import QuotedAccountCode, QuotedDate, QuotedLabel, QuotedStr, quoted
from auditor_ai.ingest import ENGLISH, FRENCH_POINT, FRENCH_SPACE, IngestOptions, NumberFormat
from auditor_ai.ingest.validate import answer_from

NUMBER_FORMATS: dict[str, NumberFormat] = {
    fmt.name: fmt for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)
}
"""Number formats by their display name, as written in a truth file."""

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def _fixture_name(value: str) -> str:
    if not _NAME.match(value):
        raise ValueError("fixture name must be lowercase letters, digits and underscores")
    return value


# Short local names for the quoted-scalar types shared with the saved mappings.
Quoted = QuotedStr
Code = QuotedAccountCode
Line = QuotedLineId
Day = QuotedDate
Amount = Annotated[Decimal, BeforeValidator(quoted), Field(allow_inf_nan=False)]
"""A signed amount written as text, e.g. ``"135000.00"``. Never a YAML number."""
Name = Annotated[str, BeforeValidator(quoted), AfterValidator(_fixture_name)]


class Outcome(StrEnum):
    """What the pipeline must do with the fixture."""

    INGEST_ERROR = "ingest_error"
    """``load_trial_balance`` raises; ``expected_errors`` are substrings of its errors."""
    BLOCKED = "blocked"
    """Ingest succeeds but release is blocked by exactly ``failing_gates``."""
    READY = "ready"
    """Release is ready for sign-off with exactly ``figures``."""


class IngestSpec(BaseModel):
    """``IngestOptions`` as plain data."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency | None = None
    number_format: Literal["1,234.50", "1 234,50", "1.234,50"] = "1,234.50"
    encoding: Literal["utf-8", "cp1256"] = "utf-8"
    sheet: Quoted | None = None
    detect_parent_accounts: bool = True
    summary_accounts: str | None = None
    """The answer about the rows that may be summary accounts: ``all``, ``none`` or codes."""

    def options(self) -> IngestOptions:
        return IngestOptions(
            currency=self.currency,
            number_format=NUMBER_FORMATS[self.number_format],
            encoding=self.encoding,
            sheet=self.sheet,
            detect_parent_accounts=self.detect_parent_accounts,
            summary_accounts=answer_from(self.summary_accounts),
        )


class Proposal(BaseModel):
    """A mapping fed to the pipeline as an untriaged agent proposal instead of the truth.

    Used to show triage and the gates catching a wrong proposal. ``line`` may be
    any line of the taxonomy, including a wrong or non-leaf one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    line: Line
    confidence: Confidence = 0.97


class ExpectedFigures(BaseModel):
    """Headline figures the released statements must show, to the minor unit."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    assets: Amount
    liabilities: Amount
    profit: Amount
    equity_including_profit: Amount


class FixtureTruth(BaseModel):
    """Everything known to be true about one fixture."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Name
    """Equals the truth file's stem (``<name>.truth.yaml``)."""
    description: Quoted
    provenance: Quoted
    """How the file was made. Fixtures are fabricated; this says so and by whom."""
    file: Quoted
    """The trial balance file, relative to the truth file."""
    entity: QuotedLabel
    period_start: Day
    period_end: Day
    ingest: IngestSpec = IngestSpec()

    mappings: dict[Code, Line] = {}
    """The correct line for every account with a balance."""
    unmapped: tuple[Code, ...] = ()
    """Zero-balance accounts deliberately left unmapped (they cannot move a figure)."""
    acceptable: dict[Code, tuple[Line, ...]] = {}
    """Other lines an evaluation may also count as correct (roadmap step 7)."""
    proposals: dict[Code, Proposal] = {}
    """Accounts fed as untriaged proposals (see ``Proposal``) instead of approved truth."""
    expected_flags: dict[Code, tuple[Quoted, ...]] = {}
    """Substrings that triage must put in each proposal's flags."""
    split: Literal["dev", "held_out"] = "dev"
    """The evaluation bucket. ``held_out`` fixtures were never used as prompt examples and
    the eval reports their accuracy separately from ``dev`` (``evals/README.md``)."""

    outcome: Outcome
    expected_errors: tuple[Quoted, ...] = ()
    failing_gates: tuple[Quoted, ...] = ()
    expected_gate_details: tuple[Quoted, ...] = ()
    """Substrings that must appear among the failing gates' details (blocked only)."""
    figures: ExpectedFigures | None = None
    expected_notes: tuple[Quoted, ...] = ()
    """Substrings that must appear among the ingest notes."""

    prior_year: Name | None = None
    """Another fixture whose released statements serve as the prior year."""
    acknowledged: tuple[Line, ...] = ()
    """Lines whose year-over-year move the accountant has acknowledged."""
    unacknowledged_moves: tuple[Line, ...] = ()
    """Lines ``yoy_changes`` must report when the acknowledgements are withheld."""

    @model_validator(mode="after")
    def _check_period(self) -> Self:
        if self.period_start > self.period_end:
            raise ValueError("period_start is after period_end")
        return self

    @model_validator(mode="after")
    def _check_outcome(self) -> Self:
        problems = []
        if self.outcome is Outcome.READY:
            if self.figures is None:
                problems.append("a ready fixture needs figures")
            if self.failing_gates or self.expected_errors:
                problems.append("a ready fixture has no failing_gates or expected_errors")
        elif self.outcome is Outcome.BLOCKED:
            if not self.failing_gates:
                problems.append("a blocked fixture needs failing_gates")
            if self.figures is not None or self.expected_errors:
                problems.append("a blocked fixture has no figures or expected_errors")
        else:
            if not self.expected_errors:
                problems.append("an ingest_error fixture needs expected_errors")
            if self.figures is not None or self.failing_gates:
                problems.append("an ingest_error fixture has no figures or failing_gates")
        if self.outcome is not Outcome.BLOCKED and self.expected_gate_details:
            problems.append("only a blocked fixture has expected_gate_details")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @model_validator(mode="after")
    def _check_accounts(self) -> Self:
        mapped = set(self.mappings)
        both = sorted(mapped & set(self.unmapped))
        if both:
            raise ValueError(f"accounts both mapped and unmapped: {', '.join(both)}")
        for field in ("acceptable", "proposals"):
            unknown = sorted(set(getattr(self, field)) - mapped)
            if unknown:
                raise ValueError(f"{field} for accounts without a mapping: {', '.join(unknown)}")
        unknown = sorted(set(self.expected_flags) - set(self.proposals))
        if unknown:
            joined = ", ".join(unknown)
            raise ValueError(f"expected_flags for accounts without a proposal: {joined}")
        return self

    @model_validator(mode="after")
    def _check_prior_year(self) -> Self:
        if self.prior_year is None and (self.acknowledged or self.unacknowledged_moves):
            raise ValueError("acknowledged and unacknowledged_moves need a prior_year")
        if self.prior_year == self.name:
            raise ValueError("a fixture cannot be its own prior year")
        return self
