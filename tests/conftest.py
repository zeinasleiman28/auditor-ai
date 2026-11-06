"""Shared fixtures. All data here is synthetic."""

import os
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import settings

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.taxonomy import Taxonomy, load_framework

# Hypothesis profiles: "dev" (default; local runs and pre-commit) keeps the suite
# fast, "ci" runs the full example count. CI sets HYPOTHESIS_PROFILE=ci.
settings.register_profile("dev", max_examples=10, deadline=None)
settings.register_profile("ci", max_examples=200, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No test reads the developer's ``.env`` or inherits an ``AUDITOR_AI_*`` variable.

    A ``.env`` selecting the local backend once made three tests build a real client and send
    the fixture's account names to the model (FINDING-3, obs-log). Tests that want a setting
    set it themselves with ``monkeypatch.setenv`` or ``Settings(...)``.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in [n for n in os.environ if n.startswith("AUDITOR_AI_")]:
        monkeypatch.delenv(name)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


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


# --- Sample TB (synthetic; ported from the Step 1 reference tb_small_usd.csv) ---

SAMPLE_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("101", "Share capital", "0", "50000.00"),
    ("120", "Retained earnings brought forward", "0", "10000.00"),
    ("164", "Long-term bank loan", "0", "20000.00"),
    ("213", "Buildings", "60000.00", "0"),
    ("2813", "Accumulated depreciation - buildings", "0", "12000.00"),
    ("370", "Merchandise inventory", "15000.00", "0"),
    ("401", "Suppliers", "0", "9000.00"),
    ("411", "Customers", "18000.00", "0"),
    ("444", "Income tax payable", "0", "2000.00"),
    ("512", "Bank - USD current account", "14000.00", "0"),
    ("531", "Cash on hand", "40000.00", "0"),
    ("601", "Purchases of goods", "40000.00", "0"),
    ("622", "Rent", "8000.00", "0"),
    ("625", "Travel and transport", "5000.00", "0"),
    ("641", "Salaries", "25000.00", "0"),
    ("661", "Interest expense", "1500.00", "0"),
    ("695", "Income tax", "2000.00", "0"),
    ("701", "Sales of goods", "0", "125000.00"),
    ("758", "Other operating income", "0", "500.00"),
)

SAMPLE_TRUTH: dict[str, str] = {
    "101": "sofp.issued_capital",
    "120": "sofp.retained_earnings",
    "164": "sofp.noncurrent_borrowings",
    "213": "sofp.property_plant_and_equipment",
    "2813": "sofp.property_plant_and_equipment",
    "370": "sofp.inventories",
    "401": "sofp.trade_and_other_current_payables",
    "411": "sofp.trade_and_other_current_receivables",
    "444": "sofp.current_tax_liabilities",
    "512": "sofp.cash_and_cash_equivalents",
    "531": "sofp.cash_and_cash_equivalents",
    "601": "pl.cost_of_sales",
    "622": "pl.administrative_expense",
    "625": "pl.distribution_costs",
    "641": "pl.administrative_expense",
    "661": "pl.finance_costs",
    "695": "pl.income_tax_expense_continuing_operations",
    "701": "pl.revenue",
    "758": "pl.other_income",
}
"""Ground-truth mappings for the sample TB."""


@pytest.fixture
def sample_tb() -> TrialBalance:
    rows = [
        TrialBalanceRow(
            account_code=code, account_name=name, debit=debit, credit=credit, currency="USD"
        )
        for code, name, debit, credit in SAMPLE_ROWS
    ]
    return TrialBalance(
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=tuple(rows),
    )


def approved(truth: dict[str, str], names: dict[str, str] | None = None) -> list[MappingDecision]:
    """Human-approved mappings for every account in ``truth``."""
    return [
        MappingDecision(
            account=AccountRef(code=code, name=(names or {}).get(code, f"account {code}")),
            target_line_id=line_id,
            confidence=1.0,
            rationale="test",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for code, line_id in truth.items()
    ]


@pytest.fixture
def sample_mappings() -> list[MappingDecision]:
    return approved(SAMPLE_TRUTH)


@pytest.fixture
def sample_truth() -> dict[str, str]:
    """A fresh copy of the sample TB's ground-truth mappings."""
    return dict(SAMPLE_TRUTH)


@pytest.fixture
def make_approved() -> Any:
    """The ``approved`` helper, as a fixture."""
    return approved


# --- The JSON Schema subset the structured-outputs API accepts ------------------------------

SUPPORTED_SCHEMA_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "anyOf",
        "allOf",
        "$ref",
        "$defs",
        "format",
    }
)
"""Per the Anthropic API reference, "JSON Schema Limitations", as cached on 2026-10-06:
basic types, ``enum``, ``const``, ``anyOf``, ``allOf``, ``$ref``/``$defs``, string formats
and ``additionalProperties: false``. Not supported there: ``minimum``, ``maximum``,
``multipleOf``, ``minLength``, ``maxLength``, recursive schemas, other array constraints.
The SDK posts a ``messages.create`` schema verbatim, so nothing else may appear."""

BASIC_JSON_TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})


def _subschemas(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every schema object reachable from ``node``, including ``node`` itself."""
    found = [node]
    for key in ("properties", "$defs"):
        found += [s for child in node.get(key, {}).values() for s in _subschemas(child)]
    if "items" in node:
        found += _subschemas(node["items"])
    for key in ("anyOf", "allOf"):
        found += [s for child in node.get(key, []) for s in _subschemas(child)]
    return found


def assert_api_schema(schema: dict[str, Any]) -> None:
    """Fail unless ``schema`` stays inside the documented subset, every ``type`` is one
    string, every object forbids extra properties and requires every property it names."""
    for node in _subschemas(schema):
        unsupported = set(node) - SUPPORTED_SCHEMA_KEYWORDS
        assert not unsupported, f"unsupported JSON Schema keyword(s): {sorted(unsupported)}"
        if "type" in node:
            assert isinstance(node["type"], str), f"type must be one string: {node['type']!r}"
            assert node["type"] in BASIC_JSON_TYPES, node["type"]
        if "additionalProperties" in node:
            assert node["additionalProperties"] is False, "additionalProperties must be false"
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False, "object allows extra properties"
            assert sorted(node.get("required", [])) == sorted(node.get("properties", {})), (
                "required must list every property"
            )


@pytest.fixture
def api_schema_check() -> Any:
    """The ``assert_api_schema`` check, as a fixture."""
    return assert_api_schema
