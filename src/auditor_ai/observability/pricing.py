"""Token prices, in ``Decimal``, and the cost of a usage (principle 6: money is never a float).

Prices are data to update, not facts the code knows; an unknown model gets no cost, never a
guess. A local model is priced under the key ``local``: zero, whatever its tag. The table
lived in ``auditor_ai.evals.clients`` until the observability increment moved it here, so the
production run metrics can price a run without importing the evals package.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

LOCAL_PRICE_KEY = "local"
_ZERO = Decimal("0")
_MILLION = Decimal("1000000")


class TokenCounts(Protocol):
    """What a usage must offer to be priced (``LLMUsage`` is one; no import of it here, so the
    observability package depends on nothing in ``mapping``)."""

    @property
    def input_tokens(self) -> int: ...
    @property
    def output_tokens(self) -> int: ...
    @property
    def cache_read_tokens(self) -> int: ...
    @property
    def cache_write_tokens(self) -> int: ...


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal = _ZERO
    cache_write: Decimal = _ZERO


PRICES_PER_MILLION: Mapping[str, Price] = {
    # Anthropic list prices as cached on 2026-10-06; update when they change.
    # checked against https://platform.claude.com/docs/en/about-claude/pricing on 2026-11-29
    # (base input, output, cache hits, 5-minute cache writes)
    "claude-fable-5-2": Price(Decimal("8"), Decimal("40"), Decimal("0.20"), Decimal("10")),
    "claude-opus-5-5": Price(Decimal("4"), Decimal("20"), Decimal("0.20"), Decimal("5")),
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("10"), Decimal("0.20"), Decimal("2.5")),
    "claude-haiku-5-5": Price(Decimal("0.10"), Decimal("0.50"), Decimal("0.01"), Decimal("0.125")),
    "oracle": Price(_ZERO, _ZERO),
    LOCAL_PRICE_KEY: Price(_ZERO, _ZERO),
}


def cost_usd(model: str, usage: TokenCounts) -> Decimal | None:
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
