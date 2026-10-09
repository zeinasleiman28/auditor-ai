"""The interface every mapping source implements (rules, saved mappings, the LLM agent).

A proposer only *proposes*: it returns ``MappingDecision`` objects, which have
no field that can carry an amount (principle 1). Triage and the release gates
decide what happens next; a proposer never sets a decision to approved.
"""

from collections.abc import Sequence
from typing import Protocol

from auditor_ai.domain import MappingDecision, TrialBalance


class MappingProposer(Protocol):
    """Something that proposes a target line for TB accounts."""

    def propose(self, tb: TrialBalance) -> Sequence[MappingDecision]:
        """Return proposals for some or all of the TB's accounts."""
        ...
