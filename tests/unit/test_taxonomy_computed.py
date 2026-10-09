"""Unit tests for computed figures and the profit-to-equity link."""

import re
from typing import Any

import pytest
from pydantic import ValidationError

from auditor_ai.taxonomy.models import Taxonomy


@pytest.fixture
def pl_data() -> dict[str, Any]:
    """A taxonomy with a P&L whose profit is declared as computed figures."""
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
                    {"id": "sofp.capital", "title": "Capital", "sign": "credit"},
                    {
                        "id": "sofp.equity_before_profit",
                        "title": "Equity before profit",
                        "subtotal_of": ["sofp.capital"],
                    },
                ],
            },
            {
                "id": "pl",
                "title": "Statement of profit or loss",
                "lines": [
                    {"id": "pl.revenue", "title": "Revenue", "sign": "credit"},
                    {"id": "pl.cost_of_sales", "title": "Cost of sales", "sign": "debit"},
                    {"id": "pl.finance_costs", "title": "Finance costs", "sign": "debit"},
                ],
                "computed": [
                    {
                        "id": "pl.gross_profit",
                        "title": "Gross profit",
                        "add": ["pl.revenue"],
                        "subtract": ["pl.cost_of_sales"],
                    },
                    {
                        "id": "pl.profit_for_the_period",
                        "title": "Profit for the period",
                        "add": ["pl.gross_profit"],
                        "subtract": ["pl.finance_costs"],
                    },
                ],
            },
        ],
        "profit_to_equity": {
            "profit": "pl.profit_for_the_period",
            "equity": "sofp.equity_before_profit",
        },
    }


def _computed(data: dict[str, Any]) -> list[dict[str, Any]]:
    figures: list[dict[str, Any]] = data["statements"][1]["computed"]
    return figures


def _reject(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(message)):
        Taxonomy.model_validate(data)


def test_valid_computed_figures_are_accepted(pl_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(pl_data)
    assert list(taxonomy.computed_by_id()) == ["pl.gross_profit", "pl.profit_for_the_period"]


def test_subtotals_in_the_profit_statement_are_not_counted_as_leaves(
    pl_data: dict[str, Any],
) -> None:
    pl_data["statements"][1]["lines"].append(
        {
            "id": "pl.expenses",
            "title": "Expenses",
            "subtotal_of": ["pl.cost_of_sales", "pl.finance_costs"],
        }
    )
    Taxonomy.model_validate(pl_data)


def test_profit_to_equity_is_optional(taxonomy_data: dict[str, Any]) -> None:
    assert Taxonomy.model_validate(taxonomy_data).profit_to_equity is None


# --- expand ------------------------------------------------------------------


def test_expand_leaf_is_itself(pl_data: dict[str, Any]) -> None:
    assert Taxonomy.model_validate(pl_data).expand("pl.revenue") == {"pl.revenue": 1}


def test_expand_subtotal_lists_its_leaves(pl_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(pl_data)
    assert taxonomy.expand("sofp.equity_before_profit") == {"sofp.capital": 1}


def test_expand_nested_computed_figure(pl_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(pl_data)
    assert taxonomy.expand("pl.profit_for_the_period") == {
        "pl.revenue": 1,
        "pl.cost_of_sales": -1,
        "pl.finance_costs": -1,
    }


def test_expand_omits_terms_that_cancel(pl_data: dict[str, Any]) -> None:
    _computed(pl_data).append(
        {
            "id": "pl.zero",
            "title": "Zero",
            "add": ["pl.gross_profit"],
            "subtract": ["pl.revenue"],
            # gross profit = revenue - cost of sales, so revenue cancels.
        }
    )
    taxonomy = Taxonomy.model_validate(pl_data)
    assert taxonomy.expand("pl.zero") == {"pl.cost_of_sales": -1}


# --- Shape of a computed figure --------------------------------------------


def test_figure_with_no_terms_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data).append({"id": "pl.empty", "title": "Empty"})
    _reject(pl_data, "computed figure 'pl.empty' has nothing to add or subtract")


def test_figure_listing_a_term_twice_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[0]["subtract"] = ["pl.cost_of_sales", "pl.revenue"]
    _reject(pl_data, "computed figure 'pl.gross_profit' lists pl.revenue more than once")


def test_figure_id_clashing_with_a_line_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[0]["id"] = "pl.revenue"
    _reject(pl_data, "computed figure id already used: pl.revenue")


# --- References and cycles --------------------------------------------------


def test_figure_referencing_unknown_item_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[0]["add"] = ["pl.sales"]
    _reject(pl_data, "references unknown line or figure 'pl.sales'")


def test_figure_referencing_another_statement_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[0]["add"] = ["pl.revenue", "sofp.cash"]
    _reject(pl_data, "computed figures must stay within one statement")


def test_subtotal_cannot_reference_a_computed_figure(pl_data: dict[str, Any]) -> None:
    pl_data["statements"][1]["lines"].append(
        {"id": "pl.total", "title": "Total", "subtotal_of": ["pl.gross_profit"]}
    )
    _reject(pl_data, "subtotal 'pl.total' references unknown line 'pl.gross_profit'")


def test_computed_cycle_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[0]["add"] = ["pl.revenue", "pl.profit_for_the_period"]
    _reject(
        pl_data,
        "computed figure cycle: pl.gross_profit -> pl.profit_for_the_period -> pl.gross_profit",
    )


# --- Profit to equity -------------------------------------------------------


def test_profit_must_be_a_computed_figure(pl_data: dict[str, Any]) -> None:
    pl_data["profit_to_equity"]["profit"] = "pl.revenue"
    _reject(pl_data, "profit_to_equity.profit 'pl.revenue' must be a computed figure")


def test_equity_must_be_a_line(pl_data: dict[str, Any]) -> None:
    pl_data["profit_to_equity"]["equity"] = "pl.gross_profit"
    _reject(pl_data, "profit_to_equity.equity 'pl.gross_profit' must be a line")


def test_equity_must_be_a_credit_line(pl_data: dict[str, Any]) -> None:
    pl_data["profit_to_equity"]["equity"] = "sofp.cash"
    _reject(pl_data, "profit_to_equity.equity 'sofp.cash' must be a credit line")


def test_profit_missing_a_leaf_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[1]["subtract"] = []
    _reject(pl_data, "pl.finance_costs counted +0, expected -1")


def test_profit_counting_a_leaf_with_the_wrong_sign_is_rejected(
    pl_data: dict[str, Any],
) -> None:
    _computed(pl_data)[1] = {
        "id": "pl.profit_for_the_period",
        "title": "Profit for the period",
        "add": ["pl.gross_profit", "pl.finance_costs"],
    }
    _reject(pl_data, "pl.finance_costs counted +1, expected -1")


def test_profit_counting_a_leaf_twice_is_rejected(pl_data: dict[str, Any]) -> None:
    _computed(pl_data)[1]["add"] = ["pl.gross_profit", "pl.revenue"]
    _reject(pl_data, "pl.revenue counted +2, expected +1")
