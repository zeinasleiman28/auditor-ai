"""The interface every mapping source implements (rules, saved mappings, the LLM agent).

A proposer only *proposes*: it returns ``MappingDecision`` objects, which have
no field that can carry an amount (principle 1). Triage and the release gates
decide what happens next; a proposer never sets a decision to approved.
"""

from collections.abc import Iterable, Sequence
from typing import Protocol

from auditor_ai.domain import MappingDecision, TrialBalance


class MappingProposer(Protocol):
    """Something that proposes a target line for TB accounts."""

    def propose(self, tb: TrialBalance) -> Sequence[MappingDecision]:
        """Return proposals for some or all of the TB's accounts."""
        ...


def unproposed_codes(tb: TrialBalance, decisions: Iterable[MappingDecision]) -> list[str]:
    """Account codes of the TB that no decision covers yet, in TB order.

    Proposers run in turn (saved mappings first, then the agent); each one is
    given only what the previous ones left.
    """
    covered = {decision.account.code for decision in decisions}
    seen: set[str] = set()
    remaining = []
    for row in tb.rows:
        code = row.account_code
        if code not in covered and code not in seen:
            seen.add(code)
            remaining.append(code)
    return remaining
