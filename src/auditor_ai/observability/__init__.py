"""Observability: structured logging, tracing and run metrics.

Responsibilities (not yet implemented):

* Structured logs with a run id per TB processed.
* Per-step timing and LLM usage (latency, tokens, cost) for the evaluation harness.
* Redaction: never log account names, amounts, client identifiers or secrets.
"""
