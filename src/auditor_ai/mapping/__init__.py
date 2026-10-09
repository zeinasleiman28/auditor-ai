"""Mapping: assign each TB account to a taxonomy statement line.

Implemented:

* Lebanese chart-class rules (``rules``), bound to and checked against a taxonomy.
* ``MappingProposer``: the interface every mapping source implements.
* Triage (``triage``): auto-pass confident, rule-clean mappings; send violations,
  low confidence, contra balances, non-chart codes and material balances to the
  accountant. Human decisions are never overridden.

Planned (roadmap steps 5 and 6):

* Reuse approved mappings saved per client from earlier periods.
* Send only new, changed or ambiguous accounts to the LLM agent, which returns
  ``MappingDecision`` proposals (line id, confidence, rationale) and never numbers.
* Treat account names as untrusted data inside prompts (prompt-injection defence).
"""

from auditor_ai.mapping.proposer import MappingProposer
from auditor_ai.mapping.rules import ChartRules, ChartRulesError
from auditor_ai.mapping.triage import RULE_PREFIX, TriagePolicy, review_flags, triage

__all__ = [
    "RULE_PREFIX",
    "ChartRules",
    "ChartRulesError",
    "MappingProposer",
    "TriagePolicy",
    "review_flags",
    "triage",
]
