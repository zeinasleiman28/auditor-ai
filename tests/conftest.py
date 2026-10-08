"""Shared fixtures. All data here is synthetic."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest


@pytest.fixture
def make_row() -> Any:
    """Build TrialBalanceRow kwargs with sensible defaults."""

    def _make(**overrides: Any) -> dict[str, Any]:
        row: dict[str, Any] = {
            "account_code": "5121",
            "account_name": "Bank - Current account",
            "debit": Decimal("100.00"),
            "credit": Decimal("0"),
            "currency": "USD",
        }
        row.update(overrides)
        return row

    return _make


@pytest.fixture
def make_tb() -> Any:
    """Build TrialBalance kwargs around a list of rows."""

    def _make(rows: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
        tb: dict[str, Any] = {
            "entity": "Synthetic Trading SARL",
            "period_start": date(2025, 1, 1),
            "period_end": date(2025, 12, 31),
            "rows": rows,
        }
        tb.update(overrides)
        return tb

    return _make
