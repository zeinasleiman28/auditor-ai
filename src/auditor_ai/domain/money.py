"""Monetary primitives. Money is ``Decimal``, never ``float`` (design principle 6).

Input policy for amounts (see docs/adr/0002-amount-input-policy.md):

* **Floats are rejected.** ``0.1 + 0.2 != 0.3`` in binary floating point, and
  a silent conversion would make tie-outs fail by fractions of a unit.
  Accepted inputs are ``Decimal``, ``int`` and numeric ``str``. Excel cells
  are stored as binary doubles, so the ingest layer must convert them
  explicitly (and visibly) before they reach the domain model.
* **Negative numbers inside a debit or credit column are rejected.** This is
  a rule about the *input format*, not about account balances. A contra
  account such as accumulated depreciation legitimately carries a credit
  balance; it is represented as a positive amount in the ``credit`` column.
  A negative debit is ambiguous (a credit? a reversal? an export bug?), so
  re-signing it is an ingest decision that must be explicit and traced, never
  something the domain model does silently.
* NaN and infinity are rejected; booleans are rejected (``True`` is an ``int``
  in Python, which would otherwise be accepted as ``1``).
"""

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints


def reject_float(value: Any) -> Any:
    """Refuse binary floating point and booleans before Pydantic coerces them."""
    if isinstance(value, bool):
        raise ValueError("amount must be a Decimal, int or numeric string, not bool")
    if isinstance(value, float):
        raise ValueError(
            "amount must be a Decimal, int or numeric string, not float "
            "(floats cannot represent money exactly; convert explicitly at ingest)"
        )
    return value


def reject_negative(value: Decimal) -> Decimal:
    """Refuse a negative number inside a debit/credit column (input-format rule)."""
    if value < 0:
        raise ValueError(
            "debit/credit columns must not contain negative numbers; a credit balance "
            "belongs in the credit column as a positive amount"
        )
    return value


ColumnAmount = Annotated[
    Decimal,
    BeforeValidator(reject_float),
    Field(allow_inf_nan=False),
    AfterValidator(reject_negative),
]
"""A non-negative amount as it appears in a TB debit or credit column."""

MINOR_UNITS: Mapping[str, int] = {
    # 0 decimal places
    "JPY": 0,
    # 2 decimal places
    "AED": 2,
    "CAD": 2,
    "CHF": 2,
    "EGP": 2,
    "EUR": 2,
    "GBP": 2,
    "LBP": 2,
    "MAD": 2,
    "QAR": 2,
    "SAR": 2,
    "SYP": 2,
    "TRY": 2,
    "USD": 2,
    # 3 decimal places
    "BHD": 3,
    "IQD": 3,
    "JOD": 3,
    "KWD": 3,
    "LYD": 3,
    "OMR": 3,
    "TND": 3,
}
"""ISO 4217 minor units (decimal places) for the currencies we accept.

Deliberately limited to currencies expected in Lebanese and MENA trial
balances. An unknown currency is an explicit error, never a silent default.
"""


def minor_unit(currency: str) -> int:
    """Decimal places of ``currency`` (ISO 4217); raises for unknown currencies."""
    try:
        return MINOR_UNITS[currency]
    except KeyError:
        raise ValueError(
            f"currency {currency!r} is not supported: its ISO 4217 minor unit is not "
            "configured (add it to auditor_ai.domain.money.MINOR_UNITS)"
        ) from None


def _supported(currency: str) -> str:
    minor_unit(currency)
    return currency


Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$"), AfterValidator(_supported)]
"""An ISO 4217 alphabetic currency code with a configured minor unit, e.g. ``LBP``."""


CENT = Decimal("0.01")


def to_cents(value: Decimal) -> Decimal:
    """Round to two decimal places with banker's rounding (round half to even).

    Used only to *compare* figures "to the cent" in tie-out checks. Stored and
    aggregated amounts keep their full precision.
    """
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


def to_minor_unit(value: Decimal, currency: str) -> Decimal:
    """Round to the currency's ISO 4217 minor unit with banker's rounding (half to even).

    Used only to *compare* figures in tie-out checks: to the cent for USD and
    LBP, to the fils for KWD. Stored and aggregated amounts keep their full
    precision.
    """
    quantum = Decimal(1).scaleb(-minor_unit(currency))
    return value.quantize(quantum, rounding=ROUND_HALF_EVEN)
