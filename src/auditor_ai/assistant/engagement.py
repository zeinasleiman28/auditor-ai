"""What the assistant may look at: one engagement, read-only.

An ``Engagement`` is a frozen snapshot of the open review: the trial balance, the mapping
decisions as they stand, the result of the release checks, and the statements of the client's
last signed period. Every lookup in ``assistant.tools`` reads from one snapshot and from
nothing else, so a question about one client can never return another client's figures: no
store, path or client id is reachable from here.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.mapping import ChartRules
from auditor_ai.statements import FinancialStatements, ReleaseResult
from auditor_ai.statements.gates import GateResult
from auditor_ai.taxonomy import Taxonomy

GateWords = Callable[[GateResult], tuple[str, tuple[str, ...]]]
"""A check's title and its details in the words the page uses."""


AccountWords = Callable[[MappingDecision], Mapping[str, Any]]
"""What is said about one account's decision: who suggested it, the explanation, the reasons
it needs a check. The page passes its own plain words; the default is the record as kept."""


def _raw_gate(result: GateResult) -> tuple[str, tuple[str, ...]]:
    return result.gate, () if result.passed else result.details


def _raw_account(decision: MappingDecision) -> Mapping[str, Any]:
    return {
        "suggested_by": decision.source.value.replace("_", " "),
        "explanation_as_recorded": decision.rationale,
        "reasons_to_check": list(decision.flags),
    }


def _as_is(text: str) -> str:
    return text


@dataclass(frozen=True)
class Engagement:
    client_id: str
    tb: TrialBalance
    decisions: tuple[MappingDecision, ...]
    taxonomy: Taxonomy
    rules: ChartRules
    release: ReleaseResult
    prior: FinancialStatements | None
    """The client's last signed period, as stored; None when there is none."""
    material_share: Decimal
    yoy_threshold: Decimal
    gate_words: GateWords = _raw_gate
    account_words: AccountWords = _raw_account
    rule_words: Callable[[str], str] = _as_is
    """A chart rule's objection in the words the page uses."""

    @property
    def reference(self) -> str:
        """How the action log names this engagement: the client and the period end."""
        return f"{self.client_id}/{self.tb.period_end.isoformat()}"

    @property
    def statements(self) -> FinancialStatements | None:
        """This period's statements; None while a check is not OK (there is never a partial
        total)."""
        return self.release.statements

    @property
    def comparative(self) -> FinancialStatements | None:
        """The last signed period when its lines can stand beside this period's."""
        fs = self.statements
        if fs is None or not fs.comparable_with(self.prior):
            return None
        return self.prior
