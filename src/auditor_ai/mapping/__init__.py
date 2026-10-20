"""Mapping: assign each TB account to a taxonomy statement line.

Implemented:

* Chart-class rules (``rules``), loaded from ``taxonomies/charts/<name>.yaml`` and
  checked against the taxonomy at startup (Lebanese chart first).
* ``MappingProposer``: the interface every mapping source implements.
* Triage (``triage``): auto-pass confident, rule-clean mappings; send violations,
  low confidence, contra balances, non-chart codes and material balances to the
  accountant. Human decisions are never overridden.
* Saved per-client mappings (``saved``): the final mappings of a released period,
  written to one versioned, append-only YAML file per client and period under the
  private data folder, and read back for the next period.
* ``PriorYearProposer`` (``prior_year``): turns a client's saved mappings into
  ``prior_year`` proposals, flagging accounts whose name, balance side or target
  line changed so they reach the accountant. ``unproposed_codes`` lists what is
  left for the next proposer.

Planned (roadmap step 6):

* Send only new, changed or ambiguous accounts to the LLM agent, which returns
  ``MappingDecision`` proposals (line id, confidence, rationale) and never numbers.
* Treat account names as untrusted data inside prompts (prompt-injection defence).
"""

from auditor_ai.mapping.prior_year import PriorYearProposer, ReuseReport
from auditor_ai.mapping.proposer import MappingProposer, unproposed_codes
from auditor_ai.mapping.rules import ChartRules, ChartRulesError, ChartSpec, ClassRule
from auditor_ai.mapping.saved import (
    Approval,
    BalanceSide,
    ClientMappings,
    MappingStore,
    SavedMapping,
    SavedMappingsError,
    save_final_mappings,
)
from auditor_ai.mapping.triage import RULE_PREFIX, TriagePolicy, review_flags, triage

__all__ = [
    "RULE_PREFIX",
    "Approval",
    "BalanceSide",
    "ChartRules",
    "ChartRulesError",
    "ChartSpec",
    "ClassRule",
    "ClientMappings",
    "MappingProposer",
    "MappingStore",
    "PriorYearProposer",
    "ReuseReport",
    "SavedMapping",
    "SavedMappingsError",
    "TriagePolicy",
    "review_flags",
    "save_final_mappings",
    "triage",
    "unproposed_codes",
]
