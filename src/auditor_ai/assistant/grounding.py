"""Is every figure in the AI's wording one that a lookup returned?

The model writes sentences; it never produces a number of its own (design principle 1). This
module enforces that after the fact: every number in an answer must be a value a lookup of the
same question returned, as written or rounded the way the sentence rounds it. An answer with a
number that is not is withheld and the looked-up figures are shown alone.

What is checked: any number with three or more digits, a decimal point or a percent sign.
Small whole numbers ("2 accounts") are counts, not amounts, and are left alone. What is not
checked: claims made in words ("doubled", "fell sharply"); the page labels every answer as a
suggestion to check against the figures shown beside it.
"""

import re
from collections.abc import Iterable, Iterator
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?%?")
_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_OVERCLAIM = re.compile(r"\b(fraud\w*|audit opinion|true and fair)\b", re.IGNORECASE)
CHECKED_DIGITS = 3
MAX_DIGITS = 60
_WIDE = Context(prec=200)


def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _strings(value)


def figures_in(data: Any) -> set[Decimal]:
    """Every number a lookup returned: its amounts, percentages and account codes (all sent as
    text), and the parts of its dates."""
    found: set[Decimal] = set()
    for text in _strings(data):
        if _PLAIN.fullmatch(text):
            found.add(abs(Decimal(text)))
        for date in _DATE.finditer(text):
            found.update(Decimal(part) for part in date.groups())
    return found


def _supported(token: str, allowed: Iterable[Decimal]) -> bool:
    digits = token.rstrip("%").replace(",", "")
    if len(digits) > MAX_DIGITS:  # no amount is this long; do not spend precision on it
        return False
    value = abs(Decimal(digits))
    places = Decimal(1).scaleb(-len(digits.partition(".")[2]))
    return any(
        known.quantize(places, rounding=ROUND_HALF_UP, context=_WIDE) == value for known in allowed
    )


def unsupported_numbers(text: str, allowed: set[Decimal]) -> tuple[str, ...]:
    """The numbers in ``text`` that no lookup returned, in the order they appear."""
    missing = []
    for match in _NUMBER.finditer(text):
        token = match.group(0)
        digits = sum(ch.isdigit() for ch in token)
        checked = digits >= CHECKED_DIGITS or "." in token or token.endswith("%")
        if checked and not _supported(token, allowed) and token not in missing:
            missing.append(token)
    return tuple(missing)


def overclaims(text: str) -> tuple[str, ...]:
    """Conclusions the figures cannot support and the assistant must never draw: that there
    is fraud, or anything that reads as an audit opinion."""
    return tuple(dict.fromkeys(match.group(0).lower() for match in _OVERCLAIM.finditer(text)))
