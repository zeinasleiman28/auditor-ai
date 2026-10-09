"""Unit tests for the deterministic statement builder."""

import re
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from auditor_ai.domain import MappingDecision, TrialBalance, TrialBalanceRow
from auditor_ai.statements import BuildError, StatementLine, build_statements
from auditor_ai.taxonomy import Taxonomy

D = Decimal


def test_sample_figures_are_exact(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    lines = {k: v.amount for k, v in fs.lines_by_id().items()}
    figures = {k: v.amount for k, v in fs.figures_by_id().items()}

    assert lines["sofp.assets"] == D("135000.00")
    assert lines["sofp.liabilities"] == D("31000.00")
    assert lines["sofp.equity_before_profit"] == D("60000.00")
    assert figures["pl.gross_profit"] == D("85000.00")
    assert figures["pl.profit_loss_from_operating_activities"] == D("47500.00")
    assert figures["pl.profit_loss_before_tax"] == D("46000.00")
    assert figures["pl.profit_loss"] == D("44000.00")
    assert fs.profit == D("44000.00")
    assert fs.equity_including_profit == D("104000.00")
    assert fs.currency == "USD"
    assert fs.framework == "ifrs_full"


def test_contra_account_nets_inside_its_line(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    ppe = build_statements(sample_tb, sample_mappings, ifrs).lines_by_id()[
        "sofp.property_plant_and_equipment"
    ]
    assert ppe == StatementLine(
        line_id="sofp.property_plant_and_equipment",
        amount=D("48000.00"),
        account_codes=("213", "2813"),
    )


def test_every_line_traces_to_its_accounts(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    lines = build_statements(sample_tb, sample_mappings, ifrs).lines_by_id()
    assert lines["pl.administrative_expense"].account_codes == ("622", "641")
    assert lines["pl.expenses"].account_codes == ("601", "622", "625", "641", "661", "695")


def test_lines_without_accounts_are_not_presented(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    lines = build_statements(sample_tb, sample_mappings, ifrs).lines_by_id()
    assert "sofp.investment_property" not in lines
    assert "pl.finance_income" not in lines


def test_lines_follow_taxonomy_order(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    sofp = build_statements(sample_tb, sample_mappings, ifrs).statements[0]
    order = [line.id for line in ifrs.statements[0].lines]
    presented = [line.line_id for line in sofp.lines]
    assert presented == sorted(presented, key=order.index)


def test_all_computed_figures_are_reported_even_when_zero(
    ifrs: Taxonomy, make_approved: Any
) -> None:
    row = TrialBalanceRow(
        account_code="512", account_name="Bank", debit="0", credit="0", currency="USD"
    )
    tb = TrialBalance(
        entity="Dormant SAL", period_start="2025-01-01", period_end="2025-12-31", rows=(row,)
    )
    fs = build_statements(tb, make_approved({"512": "sofp.cash_and_cash_equivalents"}), ifrs)
    assert {fig.amount for fig in fs.figures_by_id().values()} == {D(0)}
    assert len(fs.figures_by_id()) == 4


def test_mixed_currency_tb_is_refused(ifrs: Taxonomy) -> None:
    rows = [
        TrialBalanceRow(account_code=c, account_name="a", debit=d, credit=k, currency=cur)
        for c, d, k, cur in [
            ("512", "100", "0", "USD"),
            ("101", "0", "100", "USD"),
            ("512", "8950000", "0", "LBP"),
            ("101", "0", "8950000", "LBP"),
        ]
    ]
    tb = TrialBalance(
        entity="Dual SAL", period_start="2025-01-01", period_end="2025-12-31", rows=tuple(rows)
    )
    message = (
        "trial balance has more than one currency (LBP, USD); translation is not implemented "
        "yet and no default rate is assumed (docs/adr/0004-hyperinflation-and-fx-rates.md)"
    )
    with pytest.raises(BuildError, match=f"^{re.escape(message)}$"):
        build_statements(tb, [], ifrs)


def test_mapping_for_unknown_account_is_refused(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    make_approved: Any,
) -> None:
    ghost = make_approved({"999": "pl.revenue"})
    with pytest.raises(BuildError, match="mapping for unknown account '999'"):
        build_statements(sample_tb, [*sample_mappings, *ghost], ifrs)


@pytest.mark.parametrize("line_id", ["pl.income", "pl.gross_profit", "pl.made_up"])
def test_mapping_to_a_non_leaf_is_refused(
    sample_tb: TrialBalance,
    ifrs: Taxonomy,
    sample_truth: dict[str, str],
    make_approved: Any,
    line_id: str,
) -> None:
    mappings = make_approved({**sample_truth, "701": line_id})
    with pytest.raises(BuildError, match="which is not a leaf line"):
        build_statements(sample_tb, mappings, ifrs)


def test_taxonomy_without_profit_link_is_refused(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    no_link = ifrs.model_copy(update={"profit_to_equity": None})
    with pytest.raises(BuildError, match="declares no profit_to_equity"):
        build_statements(sample_tb, sample_mappings, no_link)


def test_statement_amounts_reject_floats() -> None:
    with pytest.raises(ValidationError):
        StatementLine(line_id="pl.revenue", amount=0.1, account_codes=("701",))  # type: ignore[arg-type]
