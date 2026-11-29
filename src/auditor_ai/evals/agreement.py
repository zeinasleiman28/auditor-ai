"""Two evaluation-only figures for the deterministic sources (increment 8). Production never
imports this module.

* **Rules-only proposals.** ``rule_decisions`` proposes, for each account whose chart class
  allows exactly one line (``ChartRules.lines_by_class``), that line. With the client's saved
  mappings first (the prior-year pair), this is the "rules-only" row: what the deterministic
  sources map with no model at all.
* **Automatic acceptance on agreement, off and on.** The flag of increment 8 (ASSUMPTION-9)
  is OFF and is not built; ``auto_accept`` computes what it *would* change from the triaged
  decisions of a run, without new product code. With it on, a proposal is accepted without the
  accountant's look when (1) a second source gives the same line: a chart rule that allows
  exactly one line for the account, or the line approved for this client last period,
  (2) that second source is not the one the proposal came from (a source never agrees with
  itself), and (3) triage has nothing against it except that the account is new. Every other
  flag (a broken rule, a large balance) still sends it to review. The figures: the review
  load with the flag off and on, and the wrong proposals that the flag on would let through
  unseen.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.evals.metrics import FixtureScore, is_correct
from auditor_ai.mapping import FIRST_SIGHT_FLAG
from auditor_ai.mapping.rules import ChartRules

RULE_RATIONALE = "The chart of accounts allows one line for this class."


def only_line(rules: ChartRules, code: str) -> str | None:
    """The one line the chart allows for this account's class, or None."""
    chart_class = rules.chart_class(code) if code else None
    lines = rules.lines_by_class.get(chart_class, frozenset()) if chart_class else frozenset()
    return next(iter(lines)) if len(lines) == 1 else None


def rule_decisions(
    tb: TrialBalance, rules: ChartRules, skip: frozenset[str] = frozenset()
) -> list[MappingDecision]:
    """A proposal for every account (not in ``skip``) whose class allows one line."""
    out: list[MappingDecision] = []
    seen = set(skip)
    for row in tb.rows:
        code = row.account_code
        line = only_line(rules, code)
        if code in seen or line is None:
            continue
        seen.add(code)
        out.append(
            MappingDecision(
                account=AccountRef(code=code, name=row.account_name),
                target_line_id=line,
                confidence=1.0,
                rationale=RULE_RATIONALE,
                source=MappingSource.RULE,
                status=MappingStatus.PROPOSED,
            )
        )
    return out


@dataclass(frozen=True)
class AutoAccept:
    """One fixture's (or a run's) review load and unseen errors, flag off and on."""

    accounts: int
    load_off: int
    """Accounts the accountant handles with the flag off (reviewed, abstained, unproposed)."""
    undetected_off: int
    """Wrong proposals nothing but the accountant's look stops (``FixtureScore``)."""
    accepted_on: int
    """Proposals the flag on would accept without the accountant's look."""
    wrong_accepted_on: int
    """Of those, the wrong ones: errors that would reach the statements unseen."""

    @property
    def load_on(self) -> int:
        return self.load_off - self.accepted_on

    def as_dict(self) -> dict[str, int | float | None]:
        share = (lambda n: n / self.accounts) if self.accounts else (lambda _n: None)
        return {
            "accounts": self.accounts,
            "review_load_off": share(self.load_off),
            "review_load_on": share(self.load_on),
            "undetected_errors_off": self.undetected_off,
            "accepted_on": self.accepted_on,
            "wrong_accepted_on": self.wrong_accepted_on,
        }


@dataclass(frozen=True)
class SecondSources:
    """What a proposal can agree with: the chart rules, and the lines approved last period."""

    rules: ChartRules
    saved: Mapping[str, str] = field(default_factory=dict)
    """Account code to the line approved for this client last period, when there is one."""


def _agrees(decision: MappingDecision, sources: SecondSources) -> bool:
    code = decision.account.code
    second = set()
    if decision.source is not MappingSource.RULE:
        second.add(only_line(sources.rules, code))
    if decision.source is not MappingSource.PRIOR_YEAR:
        second.add(sources.saved.get(code))
    return (
        decision.status in (MappingStatus.NEEDS_REVIEW, MappingStatus.PROPOSED)
        and all(flag == FIRST_SIGHT_FLAG for flag in decision.flags)
        and decision.target_line_id in second
    )


def auto_accept(
    score: FixtureScore,
    truth: Mapping[str, str],
    acceptable: Mapping[str, Sequence[str]],
    triaged: Sequence[MappingDecision],
    sources: SecondSources,
) -> AutoAccept:
    """The flag's effect on one fixture's triaged decisions (see the module docstring)."""
    accepted = [d for d in triaged if d.account.code in truth and _agrees(d, sources)]
    wrong = [
        d
        for d in accepted
        if not is_correct(d, truth[d.account.code], acceptable.get(d.account.code, ()))
    ]
    load = score.reviewed + score.abstained + score.unproposed
    return AutoAccept(score.accounts, load, score.undetected_errors, len(accepted), len(wrong))


def summed(parts: Sequence[AutoAccept]) -> AutoAccept:
    return AutoAccept(
        sum(p.accounts for p in parts),
        sum(p.load_off for p in parts),
        sum(p.undetected_off for p in parts),
        sum(p.accepted_on for p in parts),
        sum(p.wrong_accepted_on for p in parts),
    )
