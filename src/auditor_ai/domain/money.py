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

Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
"""An ISO 4217 alphabetic currency code, e.g. ``LBP`` or ``USD``."""


CENT = Decimal("0.01")


def to_cents(value: Decimal) -> Decimal:
    """Round to two decimal places with banker's rounding (round half to even).

    Used only to *compare* figures "to the cent" in tie-out checks. Stored and
    aggregated amounts keep their full precision.
    """
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)
