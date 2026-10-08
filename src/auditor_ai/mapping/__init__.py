"""Mapping: assign each TB account to a taxonomy statement line.

Responsibilities (not yet implemented):

* Reuse approved mappings saved per client from earlier periods (deterministic first).
* Apply rule-based mapping (codes, keywords in Arabic/French/English).
* Send only new, changed or ambiguous accounts to the LLM agent, which returns
  ``MappingDecision`` proposals (line id, confidence, rationale) and never numbers.
* Route low-confidence or flagged proposals to human review.
* Treat account names as untrusted data inside prompts (prompt-injection defence).
"""
