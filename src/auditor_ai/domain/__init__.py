"""Domain contracts (Pydantic v2). Every other module exchanges data through these types."""

from auditor_ai.domain.mapping import (
    FINAL_STATUSES,
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
)
from auditor_ai.domain.trial_balance import CurrencyTotals, TrialBalance, TrialBalanceRow

__all__ = [
    "FINAL_STATUSES",
    "AccountRef",
    "CurrencyTotals",
    "MappingDecision",
    "MappingSource",
    "MappingStatus",
    "TrialBalance",
    "TrialBalanceRow",
]
