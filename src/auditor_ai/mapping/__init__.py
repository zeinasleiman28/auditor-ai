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

* The LLM mapping agent (``agent``) behind the ``LLMClient`` seam (``llm``):
  proposes a line, a confidence and a rationale for the accounts nothing else
  resolved, never numbers; account names travel as data inside a JSON payload;
  the answer is constrained by a JSON schema of taxonomy leaf ids and re-checked;
  every proposal is flagged for first-sight review; a failed request costs only
  its batch. ``LocalClient`` (``local_client``) is the production client: a model
  on this machine or the firm's network, standard library only, one request per
  batch. ``auditor_ai.mapping.anthropic_client`` is the cloud adapter, off
  unless ``Settings.cloud_llm_enabled`` is true. It is not imported here: loading
  the SDK costs about three seconds, so only code that uses the adapter pays it.
  ``auditor_ai.mapping.factory`` picks the client from ``Settings.llm_backend``
  and is not re-exported here for the same reason.
"""

from auditor_ai.mapping.agent import (
    FIRST_SIGHT_FLAG,
    PROMPT_VERSION,
    AgentAbstention,
    AgentFailure,
    AgentProposer,
    AgentResult,
    response_schema,
    system_prompt,
    user_message,
)
from auditor_ai.mapping.llm import (
    LLMClient,
    LLMError,
    LLMErrorKind,
    LLMReply,
    LLMRequest,
    LLMUsage,
    estimate_input_tokens,
)
from auditor_ai.mapping.local_client import LocalClient
from auditor_ai.mapping.prior_year import PriorYearProposer, ReuseReport
from auditor_ai.mapping.prompts import PromptError, PromptSpec, default_prompt
from auditor_ai.mapping.proposer import MappingProposer, unproposed_codes, zero_balance_codes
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
    "FIRST_SIGHT_FLAG",
    "PROMPT_VERSION",
    "RULE_PREFIX",
    "AgentAbstention",
    "AgentFailure",
    "AgentProposer",
    "AgentResult",
    "Approval",
    "BalanceSide",
    "ChartRules",
    "ChartRulesError",
    "ChartSpec",
    "ClassRule",
    "ClientMappings",
    "LLMClient",
    "LLMError",
    "LLMErrorKind",
    "LLMReply",
    "LLMRequest",
    "LLMUsage",
    "LocalClient",
    "MappingProposer",
    "MappingStore",
    "PriorYearProposer",
    "PromptError",
    "PromptSpec",
    "ReuseReport",
    "SavedMapping",
    "SavedMappingsError",
    "TriagePolicy",
    "default_prompt",
    "estimate_input_tokens",
    "response_schema",
    "review_flags",
    "save_final_mappings",
    "system_prompt",
    "triage",
    "unproposed_codes",
    "user_message",
    "zero_balance_codes",
]
