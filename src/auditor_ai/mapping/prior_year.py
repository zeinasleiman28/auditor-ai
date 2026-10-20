"""Reuse a client's saved mappings as ``prior_year`` proposals for the next period.

For every account of the new trial balance that has a saved mapping, the
proposer emits a ``MappingDecision`` with ``source=PRIOR_YEAR``, confidence 1.0
(a human made exactly this mapping final last period) and ``status=PROPOSED``.
Triage then decides, as for any proposal, whether it auto-passes or goes to the
accountant.

Confidence never encodes change. When something about the account differs from
what was saved, the proposal carries a **flag** naming the difference, and
triage keeps proposer flags, so a changed account always reaches review:

* the account name differs from the name at release (a cosmetic rename or a
  code reused for something else; the accountant decides);
* the net balance is on the other side (a debit account now in credit);
* the saved target line is no longer a leaf of the loaded taxonomy.

A balance that merely grew or shrank is not a change here: the ``yoy_changes``
gate already blocks on large moves at line level, and a second threshold would
be a second source of truth.

Accounts without a saved mapping get no proposal; they are what the next
proposer (the LLM agent, roadmap step 6) and the accountant see. Saved accounts
missing from the new trial balance are counted, not proposed. The report holds
counts only, so it is safe to log.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.mapping.saved import (
    BalanceSide,
    ClientMappings,
    SavedMapping,
    SavedMappingsError,
    balance_side,
)
from auditor_ai.taxonomy import Taxonomy

UNSIGNALLING_SIDES = frozenset({BalanceSide.ZERO, BalanceSide.MIXED})
"""Sides that say nothing about a flip: no balance, or several currencies disagreeing."""


@dataclass(frozen=True)
class ReuseReport:
    """How the saved set matched the new trial balance. Counts only; nothing sensitive."""

    reused: int
    """Accounts that received a ``prior_year`` proposal."""
    changed: int
    """Of those, accounts carrying at least one change flag."""
    new: int
    """Accounts of the trial balance with no saved mapping (left for the next proposer)."""
    dropped: int
    """Saved accounts that are not in the trial balance."""


@dataclass(frozen=True)
class PriorYearProposer:
    """A ``MappingProposer`` backed by one client's saved mappings."""

    saved: ClientMappings
    taxonomy: Taxonomy

    def __post_init__(self) -> None:
        if self.saved.taxonomy_framework != self.taxonomy.framework:
            raise SavedMappingsError(
                f"saved mappings are for framework {self.saved.taxonomy_framework!r}; "
                f"the loaded taxonomy is {self.taxonomy.framework!r}. Mappings are not "
                "reused across frameworks"
            )

    def propose(self, tb: TrialBalance) -> Sequence[MappingDecision]:
        """``prior_year`` proposals for the TB accounts that have a saved mapping."""
        decisions, _ = self.propose_with_report(tb)
        return decisions

    def propose_with_report(self, tb: TrialBalance) -> tuple[list[MappingDecision], ReuseReport]:
        """The proposals plus the counts of reused, changed, new and dropped accounts."""
        by_code = self.saved.by_code()
        rows_by_code: dict[str, list[tuple[Decimal, Decimal]]] = {}
        names: dict[str, str] = {}
        for row in tb.rows:
            rows_by_code.setdefault(row.account_code, []).append((row.debit, row.credit))
            names.setdefault(row.account_code, row.account_name)
        decisions = []
        changed = 0
        for code, rows in rows_by_code.items():
            entry = by_code.get(code)
            if entry is None:
                continue
            flags = self._changes(entry, names[code], balance_side(rows))
            changed += bool(flags)
            decisions.append(self._decision(entry, names[code], flags))
        report = ReuseReport(
            reused=len(decisions),
            changed=changed,
            new=len(rows_by_code) - len(decisions),
            dropped=len(by_code) - len(decisions),
        )
        return decisions, report

    def _changes(self, entry: SavedMapping, name: str, side: BalanceSide) -> list[str]:
        since = self.saved.period_end.isoformat()
        flags = []
        if name != entry.account_name:
            flags.append(
                f"account name changed since {since}: was {entry.account_name!r}, now {name!r}"
            )
        if (
            side not in UNSIGNALLING_SIDES
            and entry.balance_side not in UNSIGNALLING_SIDES
            and side is not entry.balance_side
        ):
            flags.append(
                f"balance side changed since {since}: was {entry.balance_side.value}, "
                f"now {side.value} (account repurposed?)"
            )
        line = self.taxonomy.lines_by_id().get(entry.target_line_id)
        if line is None or line.sign is None:
            flags.append(
                f"saved target line {entry.target_line_id!r} is no longer a leaf line of "
                f"taxonomy {self.taxonomy.framework!r} version {self.taxonomy.version}"
            )
        return flags

    def _decision(self, entry: SavedMapping, name: str, flags: list[str]) -> MappingDecision:
        approved_on = entry.approved_at.date().isoformat()
        rationale = (
            f"approved by {entry.approved_by} on {approved_on} for the period ending "
            f"{self.saved.period_end.isoformat()} (mapping version {self.saved.version})"
        )
        return MappingDecision(
            account=AccountRef(code=entry.account_code, name=name),
            target_line_id=entry.target_line_id,
            confidence=1.0,
            rationale=rationale,
            source=MappingSource.PRIOR_YEAR,
            status=MappingStatus.PROPOSED,
            flags=tuple(flags),
        )
