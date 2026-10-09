"""Shared fixtures. All data here is synthetic."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from auditor_ai.taxonomy import Taxonomy, load_framework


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


@pytest.fixture
def taxonomy_data() -> dict[str, Any]:
    """A small, valid taxonomy as plain data (what a YAML file parses to)."""
    return {
        "framework": "test_framework",
        "version": "1.0",
        "status": "DRAFT",
        "statements": [
            {
                "id": "sofp",
                "title": "Statement of financial position",
                "lines": [
                    {"id": "sofp.cash", "title": "Cash", "sign": "debit"},
                    {"id": "sofp.receivables", "title": "Receivables", "sign": "debit"},
                    {
                        "id": "sofp.current_assets",
                        "title": "Current assets",
                        "subtotal_of": ["sofp.cash", "sofp.receivables"],
                    },
                    {"id": "sofp.payables", "title": "Payables", "sign": "credit"},
                ],
            },
            {
                "id": "pl",
                "title": "Statement of profit or loss",
                "lines": [{"id": "pl.revenue", "title": "Revenue", "sign": "credit"}],
            },
        ],
    }


@pytest.fixture(scope="session")
def ifrs() -> Taxonomy:
    """The committed full IFRS taxonomy, loaded once."""
    return load_framework("ifrs_full")
