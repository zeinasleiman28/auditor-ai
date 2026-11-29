"""Triage: decide whether a proposed mapping auto-passes or goes to the accountant.

Hard rule violations, an unknown or non-leaf target, low confidence, a balance
opposite to the line's normal side (a contra account?), a code outside the
chart, and material balances always go to review. Flags a proposer attached
(for example "account name changed since last period") are kept and added to:
a proposer can push a mapping toward review, never away from it. A human
decision is never overridden.
"""

from dataclasses import dataclass
from decimal import Decimal

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus, TrialBalanceRow
from auditor_ai.mapping.explanation import EXPLANATION_FLAG, mismatches
from auditor_ai.mapping.rules import ChartRules
from auditor_ai.taxonomy import Sign

RULE_PREFIX = "RULE: "
"""Flags that start with this prefix are hard violations, not soft review reasons."""


@dataclass(frozen=True)
class TriagePolicy:
    """Thresholds for auto-passing. Both are open questions for the firm."""

    auto_pass_confidence: float
    material_share: Decimal

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "TriagePolicy":
        s = settings or get_settings()
        return cls(auto_pass_confidence=s.auto_pass_confidence, material_share=s.material_share)


def _target_problems(rules: ChartRules, line_id: str) -> list[str]:
    line = rules.taxonomy.lines_by_id().get(line_id)
    if line is None:
        return [f"{RULE_PREFIX}{line_id!r} is not a line of taxonomy {rules.taxonomy.framework!r}"]
    if line.sign is None:
        return [f"{RULE_PREFIX}{line_id!r} is a subtotal; map accounts to leaf lines only"]
    return []


def review_flags(
    row: TrialBalanceRow,
    decision: MappingDecision,
    total_debit: Decimal,
    rules: ChartRules,
    policy: TriagePolicy,
) -> list[str]:
    """Soft reasons to send a mapping to the accountant. Assumes a valid leaf target."""
    flags = []
    if rules.chart_class(row.account_code) is None:
        flags.append("code not in Lebanese chart classes 1-7")
    if decision.confidence < policy.auto_pass_confidence:
        flags.append(f"low confidence ({decision.confidence:.2f})")
    net = row.debit - row.credit
    sign = rules.taxonomy.sign_of(decision.target_line_id)
    if (sign is Sign.DEBIT and net < 0) or (sign is Sign.CREDIT and net > 0):
        flags.append("balance is opposite to the line's normal side (contra account?)")
    if total_debit > 0 and abs(net) / total_debit >= policy.material_share:
        flags.append("material balance")
    return flags


def explanation_flags(
    row: TrialBalanceRow, decision: MappingDecision, rules: ChartRules
) -> list[str]:
    """A hard flag when the explanation names a class, side or code that is not the account's
    (UI rule 7): the text is then hidden and the account needs an individual decision."""
    net = row.debit - row.credit
    side = "debit" if net > 0 else "credit" if net < 0 else "zero"
    found = mismatches(
        decision.rationale,
        code=row.account_code,
        chart_class=rules.chart_class(row.account_code),
        side=side,
    )
    if not found:
        return []
    return [f"{RULE_PREFIX}{EXPLANATION_FLAG} ({'; '.join(found)})"]


def triage(
    row: TrialBalanceRow,
    decision: MappingDecision,
    total_debit: Decimal,
    rules: ChartRules,
    policy: TriagePolicy,
) -> MappingDecision:
    """Return the decision with its triage status and flags set.

    ``total_debit`` is the TB's total debits in the row's currency (the
    materiality base).
    """
    if decision.account.code != row.account_code:
        raise ValueError(
            f"decision for account {decision.account.code!r} given TB row {row.account_code!r}"
        )
    if decision.source is MappingSource.HUMAN or decision.status in (
        MappingStatus.APPROVED,
        MappingStatus.REJECTED,
    ):
        return decision
    problems = _target_problems(rules, decision.target_line_id)
    flags = [*decision.flags, *problems]
    if not problems:
        flags += [
            f"{RULE_PREFIX}{v}" for v in rules.violations(row.account_code, decision.target_line_id)
        ]
        flags += review_flags(row, decision, total_debit, rules, policy)
    flags += explanation_flags(row, decision, rules)
    status = MappingStatus.NEEDS_REVIEW if flags else MappingStatus.AUTO_PASSED
    # Re-validate rather than model_copy(update=...), which would skip validation.
    return MappingDecision.model_validate(
        {**decision.model_dump(), "status": status, "flags": tuple(flags)}
    )
