"""The review logic, independent of any screen.

A ``ReviewSession`` holds the trial balance, the triaged mappings and the
taxonomy. It lists what needs a human (``items``), applies the accountant's
decisions one account at a time, acknowledges year-over-year moves, and
produces the sign-off once every gate passes. Exact mapping changes use
``MappingDecision`` validation. User overrides and resets are stored separately.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from pydantic import TypeAdapter, ValidationError

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.domain.text import Label, Rationale
from auditor_ai.mapping import ChartRules, ClientMappings, SavedMappingsError
from auditor_ai.mapping.overrides import BalanceSheetSection, MappingOverride, OverrideStore
from auditor_ai.mapping.reference import propose_reference
from auditor_ai.mapping.saved import balance_side
from auditor_ai.review.models import ReviewAction, SignOff, statements_digest
from auditor_ai.statements import (
    BuildError,
    FinancialStatements,
    PriorYear,
    ReleaseResult,
    build_statements,
    triage_all,
    try_release,
)
from auditor_ai.statements.categories import (
    CATEGORIES,
    AccountClassification,
    CategoryTotal,
    category_totals,
    classify_accounts,
)
from auditor_ai.statements.presentation import (
    CATEGORY_SECTIONS,
    StatementReview,
    statement_review,
)
from auditor_ai.taxonomy import Taxonomy

_RATIONALE = TypeAdapter(Rationale)
_SUBCATEGORY = TypeAdapter(Label)


class ReviewError(ValueError):
    """An action that the session cannot apply (unknown account or line, wrong state)."""


@dataclass(frozen=True)
class ReviewItem:
    """One account waiting for the accountant."""

    code: str
    name: str
    balance_side: str
    currencies: str
    decision: MappingDecision | None
    """The proposal under review, or None when nothing proposed this account."""
    reason: str | None = None
    """Why the model declined to map this account, when it abstained (data, from the model)."""


@dataclass
class ReviewSession:
    tb: TrialBalance
    decisions: list[MappingDecision]
    taxonomy: Taxonomy
    reviewer: str
    client_id: str
    prior: PriorYear | None = None
    acknowledged: set[str] = field(default_factory=set)
    abstained: dict[str, str] = field(default_factory=dict)
    """The model's reason for each account it abstained on, by code. Shown with the item."""
    rules: ChartRules | None = None
    """The chart rules a human correction is checked against. A correction that breaks them
    is accepted (the accountant may override a rule) but never silently: the violation is
    returned as a warning and written into the rationale as ``override: ...``."""

    overrides: dict[str, MappingOverride] = field(default_factory=dict)
    override_store: OverrideStore | None = None
    catalog_mapping: bool = False
    saved_edits: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._leaves = {
            i for i, line in self.taxonomy.lines_by_id().items() if line.sign is not None
        }

    # --- What needs a human ----------------------------------------------------------------

    def items(self) -> list[ReviewItem]:
        """Accounts whose mapping is not final, plus accounts with no proposal, in TB order."""
        rows: dict[str, list[tuple[Decimal, Decimal]]] = {}
        names: dict[str, str] = {}
        currencies: dict[str, set[str]] = {}
        for row in self.tb.rows:
            rows.setdefault(row.account_code, []).append((row.debit, row.credit))
            names.setdefault(row.account_code, row.account_name)
            currencies.setdefault(row.account_code, set()).add(row.currency)
        by_code = {d.account.code: d for d in self.decisions}
        items = []
        for code, sides in rows.items():
            decision = by_code.get(code)
            if decision is not None and decision.status in (
                MappingStatus.AUTO_PASSED,
                MappingStatus.APPROVED,
            ):
                continue
            if decision is None and all(debit == credit for debit, credit in sides):
                continue  # a dormant account: no mapping needed, the gates do not require one
            items.append(
                ReviewItem(
                    code=code,
                    name=names[code],
                    balance_side=balance_side(sides).value,
                    currencies="/".join(sorted(currencies[code])),
                    decision=decision,
                    reason=self.abstained.get(code),
                )
            )
        return items

    def leaf_lines(self, containing: str = "") -> list[str]:
        """Leaf line ids, optionally filtered by a substring of the id or its title."""
        needle = containing.casefold()
        lines = self.taxonomy.lines_by_id()
        return sorted(
            i for i in self._leaves if needle in i.casefold() or needle in lines[i].title.casefold()
        )

    # --- Decisions ---------------------------------------------------------------------------

    def apply(self, code: str, action: ReviewAction, line_id: str | None = None) -> list[str]:
        """Apply one decision to one account. Returns the chart-rule warnings of a correction."""
        current = next((d for d in self.decisions if d.account.code == code), None)
        if action is ReviewAction.SKIP:
            return []
        if action is ReviewAction.CORRECT:
            if line_id is None:
                raise ReviewError("a correction needs a line id")
            decision, warnings = self._human(code, line_id, current)
            self._save_override(code, line_id, decision.rationale)
            self._set(code, decision)
            return warnings
        if current is None:
            raise ReviewError(f"account {code!r} has no proposal to {action.value}; map it instead")
        status = (
            MappingStatus.APPROVED if action is ReviewAction.APPROVE else MappingStatus.REJECTED
        )
        decision = MappingDecision.model_validate(
            {
                **current.model_dump(),
                "status": status,
                "rationale": f"{current.rationale} [{action.value}d by {self.reviewer}]"[:1000],
            }
        )
        if action is ReviewAction.APPROVE:
            self._save_override(code, decision.target_line_id, decision.rationale)
        self._set(code, decision)
        return []

    def correct(
        self,
        code: str,
        line_id: str,
        note: str,
        *,
        subcategory: str | None = None,
        section: BalanceSheetSection | None = None,
    ) -> list[str]:
        """A correction with the reviewer's reason, kept on the decision's rationale.

        The note is appended as ``" — note: <note>"`` and truncated to the rationale
        limit (the "mapped by" prefix is never cut). It is validated as every
        rationale is (control characters, bidi marks) before anything changes.
        Returns the chart-rule warnings (empty when the line is legal for the account).
        """
        if not note.strip():
            raise ReviewError("a correction needs a note")
        if subcategory is not None:
            try:
                subcategory = _SUBCATEGORY.validate_python(subcategory)
            except ValidationError as exc:
                raise ReviewError(f"invalid subcategory: {exc.errors()[0]['msg']}") from exc
        if line_id in CATEGORIES:
            self._account_name(code)
            section = self._resolve_section(code, line_id, section)
            try:
                note = _RATIONALE.validate_python(note)
            except ValidationError as exc:
                raise ReviewError(f"invalid note: {exc.errors()[0]['msg']}") from exc
            self._save_override(code, line_id, note, subcategory=subcategory, section=section)
            self._set(code, None)
            return []
        if section is not None:
            raise ReviewError("A detailed line already determines the statement section.")
        current = next((d for d in self.decisions if d.account.code == code), None)
        decision, warnings = self._human(code, line_id, current)
        prefix = f"{decision.rationale} — note: "
        try:
            noted = MappingDecision.model_validate(
                {**decision.model_dump(), "rationale": (prefix + note)[:1000]}
            )
        except ValidationError as exc:
            raise ReviewError(f"invalid note: {exc.errors()[0]['msg']}") from exc
        self._save_override(code, line_id, noted.rationale, subcategory=subcategory)
        self._set(code, noted)
        return warnings

    def _resolve_section(
        self, code: str, category_id: str, section: BalanceSheetSection | None
    ) -> BalanceSheetSection | None:
        if category_id not in CATEGORY_SECTIONS:
            if section is not None:
                raise ReviewError("This category already determines the statement section.")
            return None
        assignment = self.statement_review().assignments[code]
        previous = self.overrides.get(code)
        if section is None and previous is not None and previous.target == category_id:
            section = previous.section
        if section is None and assignment.default_section(category_id, code) is not None:
            return None
        if section not in assignment.section_choices(category_id, code):
            raise ReviewError("Choose a statement section for this category.")
        return section

    def _human(
        self, code: str, line_id: str, current: MappingDecision | None
    ) -> tuple[MappingDecision, list[str]]:
        """The reviewer's own decision, and the chart-rule violations it overrides."""
        if line_id not in self._leaves:
            raise ReviewError(
                f"{line_id!r} is not a leaf line of taxonomy {self.taxonomy.framework!r}"
            )
        name = self._account_name(code)
        was = f" (was {current.target_line_id})" if current else ""
        warnings = self.rules.violations(code, line_id) if self.rules is not None else []
        override = f" — override: {'; '.join(warnings)}" if warnings else ""
        decision = MappingDecision(
            account=AccountRef(code=code, name=name),
            target_line_id=line_id,
            confidence=1.0,
            rationale=f"mapped by {self.reviewer}{was}{override}"[:1000],
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        return decision, warnings

    def _account_name(self, code: str) -> str:
        name = next((row.account_name for row in self.tb.rows if row.account_code == code), None)
        if name is None:
            raise ReviewError(f"account {code!r} is not in the trial balance")
        return name

    def _save_override(
        self,
        code: str,
        target: str | None,
        note: str = "",
        *,
        subcategory: str | None = None,
        section: BalanceSheetSection | None = None,
    ) -> None:
        override = MappingOverride(target, self.reviewer, note, subcategory, section)
        if self.override_store is not None:
            try:
                self.override_store.save(self.client_id, code, override)
            except SavedMappingsError as exc:
                raise ReviewError(str(exc)) from exc
            self.saved_edits = True
        self.overrides[code] = override

    def _set(self, code: str, decision: MappingDecision | None) -> None:
        self.decisions = [d for d in self.decisions if d.account.code != code]
        if decision is not None:
            self.decisions.append(decision)

    def reset_mapping(self, code: str) -> None:
        """Restore the chart default and prevent an older signed mapping from resurfacing."""
        self._account_name(code)
        proposals: list[MappingDecision] = []
        reasons: dict[str, str] = {}
        if self.rules is not None:
            proposed, reasons = propose_reference(self.tb, self.rules, {code})
            proposals = triage_all(self.tb, proposed, self.rules)
        self._save_override(code, None)
        self._set(code, proposals[0] if proposals else None)
        self.abstained.pop(code, None)
        self.abstained.update(reasons)

    def classifications(self) -> dict[str, AccountClassification]:
        return classify_accounts(
            list(dict.fromkeys(row.account_code for row in self.tb.rows)),
            self.rules,
            self.taxonomy,
            self.decisions,
            self.overrides,
        )

    def category_totals(self) -> tuple[CategoryTotal, ...]:
        return category_totals(self.tb, self.classifications())

    def statement_review(
        self, classifications: Mapping[str, AccountClassification] | None = None
    ) -> StatementReview:
        return statement_review(
            self.tb,
            self.taxonomy,
            self.decisions,
            classifications=self.classifications() if classifications is None else classifications,
            overrides=self.overrides,
            catalog_rules=self.rules if self.catalog_mapping else None,
            declined_codes={
                code
                for code, reason in self.abstained.items()
                if reason.startswith("Standard code")
            },
        )

    def draft_statements(self) -> FinancialStatements | None:
        """Compute current detailed lines, including proposals, before release gates."""
        drafts = [d for d in self.decisions if d.status is not MappingStatus.REJECTED]
        try:
            return build_statements(self.tb, drafts, self.taxonomy)
        except BuildError:
            return None

    def acknowledge(self, line_id: str) -> None:
        if line_id not in self.taxonomy.lines_by_id():
            raise ReviewError(f"{line_id!r} is not a line of the taxonomy")
        self.acknowledged.add(line_id)

    # --- Release ----------------------------------------------------------------------------

    def prior_year(self) -> PriorYear | None:
        if self.prior is None:
            return None
        return PriorYear(self.prior.statements, frozenset(self.acknowledged))

    def release(self) -> ReleaseResult:
        return try_release(self.tb, self.decisions, self.taxonomy, self.prior_year())

    def sign_off(self, released: ReleaseResult, mappings: ClientMappings, at: datetime) -> SignOff:
        """The record of this release. Requires every gate to have passed."""
        if released.statements is None:
            raise ReviewError("cannot sign off: the gates have not all passed")
        return SignOff.model_validate(
            {
                "schema_version": 1,
                "client_id": self.client_id,
                "period_start": self.tb.period_start.isoformat(),
                "period_end": self.tb.period_end.isoformat(),
                "signed_by": self.reviewer,
                "signed_at": at.isoformat(),
                "mapping_version": mappings.version,
                "statements_sha256": statements_digest(released.statements),
                "taxonomy_framework": self.taxonomy.framework,
                "taxonomy_version": self.taxonomy.version,
                "acknowledged_lines": sorted(self.acknowledged),
                "gates": [r.gate for r in released.report.results],
            }
        )


def final_decisions(decisions: Sequence[MappingDecision]) -> list[MappingDecision]:
    """The decisions that count for release (auto-passed and approved)."""
    return [d for d in decisions if d.status in (MappingStatus.AUTO_PASSED, MappingStatus.APPROVED)]
