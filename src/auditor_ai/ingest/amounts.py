"""Turn one spreadsheet cell into an exact ``Decimal`` amount (ADR 0002).

Nothing is guessed and nothing changes silently:

* Text is parsed with the file's explicit ``NumberFormat``. Grouping must be
  well formed, so ``1,23,4`` is an error, not 1234. Currency symbols, letters
  and scientific notation are errors.
* ``(500)`` and ``-500`` are negative. Blank cells and ``-`` are zero.
* An amount with more decimal places than the currency's ISO 4217 minor unit
  is an error, whatever its type.
* A float (Excel stores numbers as binary doubles) is taken from its shortest
  representation when that is already clean, e.g. ``100.1``. If it is close
  to a clean amount (see ``float_tolerance``), e.g. ``0.30000000000000004``
  or ``110493826154.99998``, it is rounded and a note says so. Anything else
  is an error.

The sign is returned as parsed; moving a negative debit to the credit column
is the loader's job, and it records a note when it does.

Error messages name the kind of problem and never the cell's value: they end up on
the operator's stderr, and a value is client data. Notes may carry the value (they
are the reviewer's report).
"""

import math
import re
from dataclasses import dataclass
from decimal import Decimal

FLOAT_RELATIVE_TOLERANCE = Decimal("1e-12")
"""Relative distance from a clean amount that counts as a binary artefact.

A double holds about 16 significant digits and Excel shows 15, so a value that
agrees with a clean amount to 12 significant digits differs only by rounding
in Excel's arithmetic (a few thousand ULPs of slack covers long SUMs).
"""
FLOAT_ABSOLUTE_FLOOR = Decimal("1e-9")
"""Tolerance near zero, where a relative tolerance would shrink to nothing."""
FLOAT_CAP_FRACTION = Decimal("0.1")
"""The tolerance never exceeds this fraction of the minor unit, so a genuine
extra decimal (e.g. ``100.005`` in USD) is always an error, at any magnitude."""


class AmountError(ValueError):
    """A cell cannot be read as an amount; the message says why, never what the cell held."""


_TOO_MANY_PLACES = "more than {} decimal place(s), the currency's minor unit"


@dataclass(frozen=True)
class NumberFormat:
    """How a file writes numbers: thousands separators and decimal mark."""

    name: str
    thousands: tuple[str, ...]
    decimal: str


ENGLISH = NumberFormat("1,234.50", thousands=(",",), decimal=".")
"""The default: comma thousands, point decimal."""
FRENCH_SPACE = NumberFormat("1 234,50", thousands=(" ", chr(0xA0), chr(0x202F)), decimal=",")
"""French with space thousands (plain, no-break or narrow no-break), comma decimal."""
FRENCH_POINT = NumberFormat("1.234,50", thousands=(".",), decimal=",")
"""French with point thousands, comma decimal."""


def _pattern(fmt: NumberFormat) -> re.Pattern[str]:
    sep = "|".join(re.escape(s) for s in fmt.thousands)
    dec = re.escape(fmt.decimal)
    grouped = rf"\d{{1,3}}(?:(?:{sep})\d{{3}})+"
    return re.compile(rf"^(?:{grouped}|\d+)(?:{dec}(\d+))?$")


_PATTERNS = {fmt: _pattern(fmt) for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)}


def _decimal_places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _check_places(value: Decimal, minor_unit: int) -> Decimal:
    if _decimal_places(value) > minor_unit:
        raise AmountError(_TOO_MANY_PLACES.format(minor_unit))
    return value


def _parse_text(text: str, fmt: NumberFormat) -> Decimal:
    body = text.strip()
    negative = False
    if body.startswith("(") and body.endswith(")"):
        negative, body = True, body[1:-1].strip()
    elif body.startswith("-"):
        negative, body = True, body[1:].strip()
    pattern = _PATTERNS.get(fmt) or _pattern(fmt)
    match = pattern.match(body)
    if match is None:
        raise AmountError(f"not an amount in format {fmt.name}")
    integer = body[: match.start(1) - len(fmt.decimal)] if match.group(1) else body
    for sep in fmt.thousands:
        integer = integer.replace(sep, "")
    digits = integer + ("." + match.group(1) if match.group(1) else "")
    value = Decimal(digits)
    return -value if negative else value


def float_tolerance(clean: Decimal, minor_unit: int) -> Decimal:
    """How far a float may sit from ``clean`` and still be rounded to it.

    Relative to the amount (1e-12), at least 1e-9 near zero, and at most a
    tenth of the minor unit. The tolerance is relative to the result, not to
    the operands, so a small difference of two huge numbers (cancellation)
    can exceed it; that is an error, never a silent rounding.
    """
    relative = max(FLOAT_RELATIVE_TOLERANCE * abs(clean), FLOAT_ABSOLUTE_FLOOR)
    return min(relative, FLOAT_CAP_FRACTION * Decimal(1).scaleb(-minor_unit))


def _parse_float(value: float, minor_unit: int) -> tuple[Decimal, list[str]]:
    shortest = Decimal(repr(value))
    if _decimal_places(shortest) <= minor_unit:
        return shortest, []
    exact = Decimal(value)
    clean = exact.quantize(Decimal(1).scaleb(-minor_unit))
    tolerance = float_tolerance(clean, minor_unit)
    if Decimal(math.ulp(value)) > tolerance:
        raise AmountError(
            f"too large to hold {minor_unit} decimal place(s) exactly as a binary number; "
            "export amounts as text"
        )
    if abs(exact - clean) <= tolerance:
        return clean, [f"Excel value {value!r} rounded to {clean} (binary floating-point artefact)"]
    raise AmountError(_TOO_MANY_PLACES.format(minor_unit))


def parse_amount(
    raw: object, *, number_format: NumberFormat = ENGLISH, minor_unit: int
) -> tuple[Decimal, list[str]]:
    """Parse a cell into an amount and the notes describing any conversion."""
    if raw is None:
        return Decimal(0), []
    if isinstance(raw, bool):
        raise AmountError("a boolean is not an amount")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise AmountError("not a finite amount")
        return _parse_float(raw, minor_unit)
    if isinstance(raw, int):
        return Decimal(raw), []
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise AmountError("not a finite amount")
        return _check_places(raw, minor_unit), []
    if isinstance(raw, str):
        if raw.strip() in ("", "-"):
            return Decimal(0), []
        # The pattern admits digits only, so Decimal() below cannot fail.
        return _check_places(_parse_text(raw, number_format), minor_unit), []
    raise AmountError(f"a {type(raw).__name__} value is not an amount")
