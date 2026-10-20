"""Unit tests for the release gates. Each gate has at least one test showing it blocks."""

from decimal import Decimal
from typing import Any

import pytest

from auditor_ai.domain import MappingDecision, MappingStatus, TrialBalance, TrialBalanceRow
from auditor_ai.statements import (
    FinancialStatements,
    GateResult,
    PriorYear,
    StatementFigure,
    StatementLine,
    build_statements,
    gate_balance_sheet_balances,
    gate_mapping_coverage,
    gate_mappings_final,
    gate_tb_balanced,
    gate_ties_to_tb,
    gate_yoy_changes,
    run_gates,
)
from auditor_ai.taxonomy import Taxonomy

D = Decimal


@pytest.fixture
def fs(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> FinancialStatements:
    return build_statements(sample_tb, sample_mappings, ifrs)


def _replace_line(fs: FinancialStatements, line_id: str, **update: Any) -> FinancialStatements:
    statements = tuple(
        s.model_copy(
            update={
                "lines": tuple(
                    line.model_copy(update=update) if line.line_id == line_id else line
                    for line in s.lines
                )
            }
        )
        for s in fs.statements
    )
    return fs.model_copy(update={"statements": statements})


def _drop_line(fs: FinancialStatements, line_id: str) -> FinancialStatements:
    statements = tuple(
        s.model_copy(update={"lines": tuple(x for x in s.lines if x.line_id != line_id)})
        for s in fs.statements
    )
    return fs.model_copy(update={"statements": statements})


def _replace_figure(
    fs: FinancialStatements, figure_id: str, amount: Decimal
) -> FinancialStatements:
    statements = tuple(
        s.model_copy(
            update={
                "figures": tuple(
                    StatementFigure(figure_id=f.figure_id, amount=amount)
                    if f.figure_id == figure_id
                    else f
                    for f in s.figures
                )
            }
        )
        for s in fs.statements
    )
    return fs.model_copy(update={"statements": statements})


def _drop_figure(fs: FinancialStatements, figure_id: str) -> FinancialStatements:
    statements = tuple(
        s.model_copy(update={"figures": tuple(f for f in s.figures if f.figure_id != figure_id)})
        for s in fs.statements
    )
    return fs.model_copy(update={"statements": statements})


# --- Happy path -------------------------------------------------------------


def test_all_gates_pass_on_the_sample(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    report = run_gates(sample_tb, sample_mappings, fs, ifrs)
    assert report.passed, report.failures
    assert [r.gate for r in report.results] == [
        "tb_balanced",
        "mapping_coverage",
        "mappings_final",
        "ties_to_tb",
        "assets_eq_liabilities_plus_equity",
        "yoy_changes",
    ]


def test_missing_statements_fail(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    report = run_gates(sample_tb, sample_mappings, None, ifrs)
    assert not report.passed
    assert [r.gate for r in report.failures] == ["statements_built"]


# --- 1. tb_balanced (second line of defence) ---------------------------------


def test_unbalanced_tb_is_caught_even_if_validation_was_bypassed(sample_tb: TrialBalance) -> None:
    # TrialBalance refuses to construct unbalanced; model_construct skips validation
    # to prove the gate does not rely on that.
    rows = list(sample_tb.rows)
    rows[0] = TrialBalanceRow.model_construct(**{**rows[0].model_dump(), "credit": D("50000.01")})
    tb = TrialBalance.model_construct(**{**sample_tb.model_dump(), "rows": tuple(rows)})
    result = gate_tb_balanced(tb)
    assert not result.passed
    assert result.details == ("USD: debits - credits = -0.01",)


def test_balanced_tb_passes(sample_tb: TrialBalance) -> None:
    assert gate_tb_balanced(sample_tb).passed


def test_kwd_tb_off_by_one_fils_is_caught(sample_tb: TrialBalance) -> None:
    # "To the cent" would round -0.001 to 0.00 and pass; KWD has 3 decimals.
    rows = [
        TrialBalanceRow.model_construct(**{**row.model_dump(), "currency": "KWD"})
        for row in sample_tb.rows
    ]
    rows[0] = TrialBalanceRow.model_construct(**{**rows[0].model_dump(), "credit": D("50000.001")})
    tb = TrialBalance.model_construct(**{**sample_tb.model_dump(), "rows": tuple(rows)})
    assert gate_tb_balanced(tb).details == ("KWD: debits - credits = -0.001",)


# --- 2. mapping_coverage -----------------------------------------------------


def test_unmapped_account_blocks(
    sample_tb: TrialBalance, make_approved: Any, sample_truth: dict[str, str]
) -> None:
    del sample_truth["758"]
    result = gate_mapping_coverage(sample_tb, make_approved(sample_truth))
    assert result.details == ("unmapped account: 758",)


def test_double_mapped_account_blocks(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], make_approved: Any
) -> None:
    extra = make_approved({"101": "sofp.other_reserves"})
    result = gate_mapping_coverage(sample_tb, [*sample_mappings, *extra])
    assert result.details == ("mapped 2 times: 101",)


def test_mapping_to_unknown_account_blocks(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], make_approved: Any
) -> None:
    ghost = make_approved({"999": "pl.revenue"})
    result = gate_mapping_coverage(sample_tb, [*sample_mappings, *ghost])
    assert result.details == ("mapping for unknown account: 999",)


def test_zero_balance_account_may_stay_unmapped(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision]
) -> None:
    dormant = TrialBalanceRow(
        account_code="530", account_name="Petty cash", debit="0", credit="0", currency="USD"
    )
    tb = sample_tb.model_copy(update={"rows": (*sample_tb.rows, dormant)})
    assert gate_mapping_coverage(tb, sample_mappings).passed


# --- 3. mappings_final -------------------------------------------------------


@pytest.mark.parametrize(
    "status", [MappingStatus.PROPOSED, MappingStatus.NEEDS_REVIEW, MappingStatus.REJECTED]
)
def test_non_final_status_blocks(
    sample_mappings: list[MappingDecision], status: MappingStatus
) -> None:
    pending = [sample_mappings[0].model_copy(update={"status": status}), *sample_mappings[1:]]
    result = gate_mappings_final(pending)
    assert result.details == (f"101: status {status}",)


def test_auto_passed_counts_as_final(sample_mappings: list[MappingDecision]) -> None:
    auto = [m.model_copy(update={"status": MappingStatus.AUTO_PASSED}) for m in sample_mappings]
    assert gate_mappings_final(auto).passed


# --- 4. ties_to_tb -----------------------------------------------------------


def _ties(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> tuple[str, ...]:
    return gate_ties_to_tb(sample_tb, sample_mappings, fs, ifrs).details


def test_ties_on_the_sample(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    assert _ties(sample_tb, sample_mappings, fs, ifrs) == ()


def test_tampered_leaf_amount_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _replace_line(fs, "sofp.inventories", amount=D("15000.01"))
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "sofp.inventories: shows 15000.01, TB gives 15000.00",
    )


@pytest.fixture
def kwd(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> tuple[TrialBalance, FinancialStatements]:
    """The sample TB in KWD (3 decimal places) and its statements."""
    rows = [row.model_copy(update={"currency": "KWD"}) for row in sample_tb.rows]
    tb = TrialBalance(**{**sample_tb.model_dump(), "rows": rows})
    return tb, build_statements(tb, sample_mappings, ifrs)


def test_kwd_statements_pass_every_gate(
    kwd: tuple[TrialBalance, FinancialStatements],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> None:
    tb, fs = kwd
    assert fs.currency == "KWD"
    assert run_gates(tb, sample_mappings, fs, ifrs).passed


def test_kwd_line_off_by_one_fils_is_caught(
    kwd: tuple[TrialBalance, FinancialStatements],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> None:
    # "To the cent" would round both to 15000.00 and pass.
    tb, fs = kwd
    bad = _replace_line(fs, "sofp.inventories", amount=D("15000.004"))
    assert _ties(tb, sample_mappings, bad, ifrs) == (
        "sofp.inventories: shows 15000.004, TB gives 15000.00",
    )


def test_kwd_figure_profit_and_equity_off_by_one_fils_are_caught(
    kwd: tuple[TrialBalance, FinancialStatements],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> None:
    tb, fs = kwd
    fils = D("0.001")
    gross_profit = fs.figures_by_id()["pl.gross_profit"].amount
    bad = _replace_figure(fs, "pl.gross_profit", gross_profit + fils)
    bad = bad.model_copy(
        update={
            "profit": fs.profit + fils,
            "equity_including_profit": fs.equity_including_profit + fils,
        }
    )
    assert _ties(tb, sample_mappings, bad, ifrs) == (
        f"pl.gross_profit: shows {gross_profit + fils}, TB gives {gross_profit}",
        f"profit shows {fs.profit + fils}, TB income - expenses gives {fs.profit}",
        (
            f"equity including profit shows {fs.equity_including_profit + fils}, "
            f"TB gives {fs.equity_including_profit}"
        ),
    )


def test_kwd_balance_sheet_off_by_one_fils_blocks(
    kwd: tuple[TrialBalance, FinancialStatements], ifrs: Taxonomy
) -> None:
    _, fs = kwd
    bad = _replace_line(fs, "sofp.inventories", amount=D("15000.001"))
    assert gate_balance_sheet_balances(bad, ifrs).details == ("A - (L + E) = 0.001",)


def test_tampered_subtotal_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _replace_line(fs, "sofp.assets", amount=D("135001.00"))
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "sofp.assets: shows 135001.00, TB gives 135000.00",
    )


@pytest.mark.parametrize(
    "case",
    [
        ("pl.gross_profit", "85000.00"),
        ("pl.profit_loss_from_operating_activities", "47500.00"),
        ("pl.profit_loss_before_tax", "46000.00"),
        ("pl.profit_loss", "44000.00"),
    ],
    ids=lambda case: case[0],
)
def test_each_tampered_computed_figure_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
    case: tuple[str, str],
) -> None:
    figure_id, true_amount = case
    bad = _replace_figure(fs, figure_id, D(true_amount) + 1)
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        f"{figure_id}: shows {D(true_amount) + 1}, TB gives {true_amount}",
    )


def test_tampered_profit_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = fs.model_copy(update={"profit": D("44000.01")})
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "profit shows 44000.01, TB income - expenses gives 44000.00",
    )


def test_tampered_equity_including_profit_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = fs.model_copy(update={"equity_including_profit": D("60000.00")})
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "equity including profit shows 60000.00, TB gives 104000.00",
    )


def test_missing_computed_figure_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _drop_figure(fs, "pl.gross_profit")
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "pl.gross_profit: missing from statements (TB gives 85000.00)",
    )


def test_dropped_line_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    details = _ties(sample_tb, sample_mappings, _drop_line(fs, "sofp.inventories"), ifrs)
    assert "sofp.inventories: missing from statements (TB accounts 370)" in details
    assert "370 mapped but missing from statements" in details


def test_account_moved_to_another_line_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _replace_line(fs, "pl.distribution_costs", account_codes=("622",))
    details = _ties(sample_tb, sample_mappings, bad, ifrs)
    assert "pl.distribution_costs: shows accounts 622, mappings give 625" in details
    assert "622 appears on 2 lines" in details
    assert "625 mapped but missing from statements" in details


def test_line_not_in_taxonomy_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    extra = StatementLine(line_id="pl.made_up", amount=D(0), account_codes=())
    sofp, pl = fs.statements
    bad = fs.model_copy(
        update={"statements": (sofp, pl.model_copy(update={"lines": (*pl.lines, extra)}))}
    )
    assert _ties(sample_tb, sample_mappings, bad, ifrs) == (
        "pl.made_up: not a line of the taxonomy",
    )


def test_mapping_to_unknown_account_is_ignored_by_ties(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
    make_approved: Any,
) -> None:
    # Reported by mapping_coverage; ties_to_tb recomputes from accounts that exist.
    ghost = make_approved({"999": "pl.revenue"})
    assert _ties(sample_tb, [*sample_mappings, *ghost], fs, ifrs) == ()


def test_taxonomy_without_profit_link_fails_ties(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    no_link = ifrs.model_copy(update={"profit_to_equity": None})
    assert _ties(sample_tb, sample_mappings, fs, no_link) == (
        "taxonomy declares no profit_to_equity; profit cannot be checked",
    )


# --- 5. assets_eq_liabilities_plus_equity ------------------------------------


def test_balance_sheet_balances_on_the_sample(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    assert gate_balance_sheet_balances(fs, ifrs).passed


def test_unbalanced_balance_sheet_blocks(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    bad = _replace_line(fs, "sofp.inventories", amount=D("15000.50"))
    assert gate_balance_sheet_balances(bad, ifrs).details == ("A - (L + E) = 0.50",)


def test_wrong_profit_unbalances_the_balance_sheet(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    bad = fs.model_copy(update={"profit": D("43000.00")})
    assert gate_balance_sheet_balances(bad, ifrs).details == ("A - (L + E) = 1000.00",)


def test_balance_sheet_gate_needs_profit_link(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    no_link = ifrs.model_copy(update={"profit_to_equity": None})
    assert not gate_balance_sheet_balances(fs, no_link).passed


# --- 6. yoy_changes ----------------------------------------------------------


def _with_revenue(fs: FinancialStatements, amount: str) -> FinancialStatements:
    return _replace_line(fs, "pl.revenue", amount=D(amount))


def test_no_prior_year_is_skipped(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    result = gate_yoy_changes(fs, None, ifrs)
    assert result.passed
    assert result.details == ("no prior year: skipped",)


def test_large_change_needs_acknowledgement(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "50000.00"))
    result = gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25"))
    assert result.details == ("pl.revenue: 50000.00 -> 125000.00 (not acknowledged)",)


def test_acknowledged_change_passes(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "50000.00"), acknowledged=frozenset({"pl.revenue"}))
    assert gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25")).passed


def test_change_at_threshold_passes(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "100000.00"))  # +25% exactly
    assert gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25")).passed


def test_change_just_above_threshold_blocks(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "99999.00"))
    assert not gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25")).passed


def test_decrease_counts_as_a_change(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "200000.00"))  # -37.5%
    assert not gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25")).passed


def test_new_line_counts_as_a_large_change(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_drop_line(fs, "sofp.inventories"))
    result = gate_yoy_changes(fs, prior, ifrs, threshold=D("0.25"))
    assert result.details == ("sofp.inventories: 0 -> 15000.00 (not acknowledged)",)


def test_disappeared_line_counts_as_a_large_change(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(fs)
    current = _drop_line(fs, "sofp.inventories")
    result = gate_yoy_changes(current, prior, ifrs, threshold=D("0.25"))
    assert result.details == ("sofp.inventories: 15000.00 -> 0 (not acknowledged)",)


def test_unchanged_year_passes(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    assert gate_yoy_changes(fs, PriorYear(fs), ifrs, threshold=D("0.25")).passed


def test_threshold_defaults_to_settings(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "110000.00"))  # +13.6%, below the 25% default
    assert gate_yoy_changes(fs, prior, ifrs).passed


def test_yoy_gate_runs_inside_run_gates(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    prior = PriorYear(_with_revenue(fs, "50000.00"))
    report = run_gates(sample_tb, sample_mappings, fs, ifrs, prior)
    assert [r.gate for r in report.failures] == ["yoy_changes"]


# --- Mutation-testing regressions -------------------------------------------


def test_unknown_account_listed_first_does_not_hide_later_mappings(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
    make_approved: Any,
) -> None:
    ghost = make_approved({"999": "pl.revenue"})
    assert _ties(sample_tb, [*ghost, *sample_mappings], fs, ifrs) == ()


def test_dropped_multi_account_line_lists_every_account(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    details = _ties(
        sample_tb, sample_mappings, _drop_line(fs, "sofp.cash_and_cash_equivalents"), ifrs
    )
    assert (
        "sofp.cash_and_cash_equivalents: missing from statements (TB accounts 512, 531)" in details
    )


def test_line_shown_without_its_accounts_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _replace_line(fs, "sofp.cash_and_cash_equivalents", account_codes=())
    details = _ties(sample_tb, sample_mappings, bad, ifrs)
    assert "sofp.cash_and_cash_equivalents: shows accounts -, mappings give 512, 531" in details


def test_line_shown_with_an_extra_account_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    bad = _replace_line(fs, "sofp.cash_and_cash_equivalents", account_codes=("512", "531", "622"))
    details = _ties(sample_tb, sample_mappings, bad, ifrs)
    assert (
        "sofp.cash_and_cash_equivalents: shows accounts 512, 531, 622, mappings give 512, 531"
        in details
    )


def test_line_shown_with_accounts_it_should_not_have_is_caught(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    fs: FinancialStatements,
    ifrs: Taxonomy,
) -> None:
    extra = StatementLine(line_id="sofp.investment_property", amount=D(0), account_codes=("512",))
    sofp, pl = fs.statements
    bad = fs.model_copy(
        update={"statements": (sofp.model_copy(update={"lines": (*sofp.lines, extra)}), pl)}
    )
    details = _ties(sample_tb, sample_mappings, bad, ifrs)
    assert "sofp.investment_property: shows accounts 512, mappings give -" in details


def test_balance_sheet_gate_without_profit_link_reports_exactly(
    fs: FinancialStatements, ifrs: Taxonomy
) -> None:
    no_link = ifrs.model_copy(update={"profit_to_equity": None})
    assert gate_balance_sheet_balances(fs, no_link) == GateResult(
        gate="assets_eq_liabilities_plus_equity",
        passed=False,
        details=("taxonomy declares no profit_to_equity",),
    )


def test_explicit_yoy_threshold_overrides_settings(fs: FinancialStatements, ifrs: Taxonomy) -> None:
    prior = PriorYear(_with_revenue(fs, "110000.00"))  # +13.6%: under 25%, over 10%
    assert not gate_yoy_changes(fs, prior, ifrs, threshold=D("0.10")).passed


def test_statements_not_built_is_reported_exactly(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    report = run_gates(sample_tb, sample_mappings, None, ifrs)
    assert report.failures == (
        GateResult(gate="statements_built", passed=False, details=("not built",)),
    )


def test_build_error_text_becomes_the_gate_detail(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    report = run_gates(sample_tb, sample_mappings, None, ifrs, build_error="why it failed")
    assert report.failures == (
        GateResult(gate="statements_built", passed=False, details=("why it failed",)),
    )
