"""Model clients for evaluation runs.

* ``OracleClient`` answers from the fixtures' ground truth. It validates the
  harness (a perfect model must score 100% with zero undetected errors) and
  gives the cost floor: zero tokens.
* The local model is ``auditor_ai.mapping.local_client.LocalClient``, the
  production client (ADR 0006); ``OpenAICompatibleClient`` is kept here as an
  alias for one release.
* The cloud client is ``auditor_ai.mapping.anthropic_client.AnthropicClient``,
  behind the cloud switch.

``PRICES_PER_MILLION`` turns token counts into cost. Prices are data to update,
not facts the code knows; an unknown model gets no cost, never a guess.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

from auditor_ai.mapping import LLMClient, LLMReply, LLMRequest, LLMUsage
from auditor_ai.mapping.local_client import LocalClient

OpenAICompatibleClient = LocalClient
"""Alias kept for one release; it moved to ``auditor_ai.mapping.local_client`` in
increment 4 (its default timeout is now 300 s, as decided there). Use ``LocalClient``."""


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float = 0.0
    cache_write: float = 0.0


PRICES_PER_MILLION: Mapping[str, Price] = {
    # Anthropic list prices as cached on 2026-10-06; update when they change.
    "claude-opus-5-5": Price(input=4.0, output=20.0, cache_read=0.20, cache_write=5.0),
    "claude-sonnet-5-5": Price(input=2.0, output=10.0, cache_read=0.20, cache_write=2.5),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
    "oracle": Price(input=0.0, output=0.0),
}


def cost_usd(model: str, usage: LLMUsage) -> float | None:
    """Cost of ``usage`` on ``model``, or None when the model's price is not known."""
    price = PRICES_PER_MILLION.get(model)
    if price is None:
        return None
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    ) / 1_000_000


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
