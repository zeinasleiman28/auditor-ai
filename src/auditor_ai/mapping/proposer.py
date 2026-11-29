"""The interface every mapping source implements (rules, saved mappings, the LLM agent).

A proposer only *proposes*: it returns ``MappingDecision`` objects, which have
no field that can carry an amount (principle 1). Triage and the release gates
decide what happens next; a proposer never sets a decision to approved.
"""

from collections.abc import Iterable, Sequence
from typing import Protocol

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.mapping.saved import BalanceSide, ClientMappings


class MappingProposer(Protocol):
    """Something that proposes a target line for TB accounts."""

    def propose(self, tb: TrialBalance) -> Sequence[MappingDecision]:
        """Return proposals for some or all of the TB's accounts."""
        ...


def zero_balance_codes(tb: TrialBalance, saved: ClientMappings | None = None) -> list[str]:
    """Accounts that are zero in every currency and had no balance last period: they change no
    figure, so they are set aside (no model call, no decision), in TB order.

    "Zero" is the gates' test: debit equals credit on every row of the code. Last period's
    balance is read from the client's saved mappings (the side each account had when it was
    signed); an account with a balance then still goes through mapping."""
    live = {r.account_code for r in tb.rows if r.debit != r.credit}
    had_balance = (
        set()
        if saved is None
        else {e.account_code for e in saved.entries if e.balance_side is not BalanceSide.ZERO}
    )
    seen: set[str] = set()
    codes = []
    for row in tb.rows:
        code = row.account_code
        if code not in seen and code not in live and code not in had_balance:
            seen.add(code)
            codes.append(code)
    return codes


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
