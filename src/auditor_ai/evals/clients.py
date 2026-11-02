"""Model clients for evaluation runs.

* ``OracleClient`` answers from the fixtures' ground truth. It validates the
  harness (a perfect model must score 100% with zero undetected errors) and
  gives the cost floor: zero tokens.
* The local model is ``auditor_ai.mapping.local_client.LocalClient``, the
  production client (ADR 0006); ``OpenAICompatibleClient`` is kept here as an
  alias for one release.
* The cloud client is ``auditor_ai.mapping.anthropic_client.AnthropicClient``,
  behind the cloud switch.

``PRICES_PER_MILLION`` turns token counts into cost, in ``Decimal`` (principle 6:
money is never a float). Prices are data to update, not facts the code knows; an
unknown model gets no cost, never a guess. A local model is priced under the key
``local``: zero, whatever its tag.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from auditor_ai.mapping import LLMClient, LLMReply, LLMRequest, LLMUsage
from auditor_ai.mapping.local_client import LocalClient

OpenAICompatibleClient = LocalClient
"""Alias kept for one release; it moved to ``auditor_ai.mapping.local_client`` in
increment 4 (its default timeout is now 300 s, as decided there). Use ``LocalClient``."""

LOCAL_PRICE_KEY = "local"
_ZERO = Decimal("0")
_MILLION = Decimal("1000000")


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal = _ZERO
    cache_write: Decimal = _ZERO


PRICES_PER_MILLION: Mapping[str, Price] = {
    # Anthropic list prices as cached on 2026-10-06; update when they change.
    "claude-opus-5-5": Price(Decimal("4"), Decimal("20"), Decimal("0.20"), Decimal("5")),
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("10"), Decimal("0.20"), Decimal("2.5")),
    "claude-haiku-5-5": Price(Decimal("0.10"), Decimal("0.50"), Decimal("0.01"), Decimal("0.125")),
    "oracle": Price(_ZERO, _ZERO),
    LOCAL_PRICE_KEY: Price(_ZERO, _ZERO),
}


def cost_usd(model: str, usage: LLMUsage) -> Decimal | None:
    """Cost of ``usage`` on ``model``, or None when the model's price is not known."""
    price = PRICES_PER_MILLION.get(model)
    if price is None:
        return None
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    ) / _MILLION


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
