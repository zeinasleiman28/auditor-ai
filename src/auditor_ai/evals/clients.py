"""Model clients for evaluation runs.

* ``OracleClient`` answers from the fixtures' ground truth. It validates the
  harness (a perfect model must score 100% with zero undetected errors) and
  gives the cost floor: zero tokens.
* The local model is ``auditor_ai.mapping.local_client.LocalClient``, the
  production client (ADR 0006); ``OpenAICompatibleClient`` is kept here as an
  alias for one release.
* The cloud client is ``auditor_ai.mapping.anthropic_client.AnthropicClient``,
  behind the cloud switch.

``PRICES_PER_MILLION`` and ``cost_usd`` turn token counts into cost, in ``Decimal``
(principle 6: money is never a float). They live in ``auditor_ai.observability.pricing``
since the observability increment (production prices its own runs) and are re-exported
here unchanged.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

from auditor_ai.mapping import LLMClient, LLMReply, LLMRequest, LLMUsage
from auditor_ai.mapping.local_client import LocalClient
from auditor_ai.observability.pricing import LOCAL_PRICE_KEY, PRICES_PER_MILLION, Price, cost_usd

__all__ = [
    "LOCAL_PRICE_KEY",
    "PRICES_PER_MILLION",
    "OpenAICompatibleClient",
    "OracleClient",
    "Price",
    "Timed",
    "cost_usd",
]

OpenAICompatibleClient = LocalClient
"""Alias kept for one release; it moved to ``auditor_ai.mapping.local_client`` in
increment 4 (its default timeout is now 300 s, as decided there). Use ``LocalClient``."""


@dataclass
class OracleClient:
    """Answers every account from the truth it was given, at confidence 1.0."""

    truth: Mapping[str, str]
    model: str = "oracle"
    requests: int = field(default=0)

    def complete(self, request: LLMRequest) -> LLMReply:
        self.requests += 1
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": self.truth[a["code"]],
                "confidence": 1.0,
                "rationale": "ground truth",
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), self.model, LLMUsage())


@dataclass
class Timed:
    """Wraps a client and records wall-clock seconds per request."""

    inner: LLMClient
    seconds: list[float] = field(default_factory=list)

    def complete(self, request: LLMRequest) -> LLMReply:
        start = time.perf_counter()
        try:
            return self.inner.complete(request)
        finally:
            self.seconds.append(time.perf_counter() - start)
