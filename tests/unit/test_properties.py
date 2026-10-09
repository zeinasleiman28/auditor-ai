"""Property tests: for ANY balanced TB and ANY complete mapping, the math holds."""

from datetime import date
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.statements import build_statements, gate_ties_to_tb, try_release
from auditor_ai.taxonomy import Taxonomy, load_framework

D = Decimal
IFRS: Taxonomy = load_framework("ifrs_full")  # module level: Hypothesis forbids function fixtures
LEAVES = sorted(i for i, line in IFRS.lines_by_id().items() if line.sign is not None)
PL_LEAVES = {line.id for line in IFRS.statements[1].lines if line.sign is not None}

amounts = st.decimals(
    min_value=0, max_value=D("1e9"), places=2, allow_nan=False, allow_infinity=False
)


@st.composite
def balanced_tb_and_mappings(draw: st.DrawFn) -> tuple[TrialBalance, list[MappingDecision]]:
    n = draw(st.integers(min_value=1, max_value=40))
    rows = []
    for i in range(n):
        rows.append(
            TrialBalanceRow(
                account_code=f"{i + 1}000",
                account_name=f"account {i}",
                debit=draw(amounts),
                credit=draw(amounts),
                currency="USD",
            )
        )
    diff = sum((r.debit - r.credit for r in rows), D(0))
    rows.append(
        TrialBalanceRow(
            account_code="PLUG",
            account_name="balancing account",
            debit=max(-diff, D(0)),
            credit=max(diff, D(0)),
            currency="USD",
        )
    )
    tb = TrialBalance(
        entity="Property SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=tuple(rows),
    )
    mappings = [
        MappingDecision(
            account=AccountRef(code=r.account_code, name=r.account_name),
            target_line_id=draw(st.sampled_from(LEAVES)),
            confidence=1.0,
            rationale="property test",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for r in rows
    ]
    return tb, mappings


@settings(max_examples=200, deadline=None)
@given(balanced_tb_and_mappings())
def test_any_balanced_tb_with_complete_mappings_is_ready_for_sign_off(
    data: tuple[TrialBalance, list[MappingDecision]],
) -> None:
    tb, mappings = data
    result = try_release(tb, mappings, IFRS)
    assert result.ready_for_sign_off, result.report.failures


@settings(max_examples=100, deadline=None)
@given(balanced_tb_and_mappings(), st.data())
def test_any_one_cent_change_to_any_line_is_caught(
    data: tuple[TrialBalance, list[MappingDecision]], pick: st.DataObject
) -> None:
    tb, mappings = data
    fs = build_statements(tb, mappings, IFRS)
    candidates = [(i, j) for i, s in enumerate(fs.statements) for j in range(len(s.lines))]
    i, j = pick.draw(st.sampled_from(candidates))
    statement = fs.statements[i]
    line = statement.lines[j]
    nudged = line.model_copy(update={"amount": line.amount + D("0.01")})
    lines = (*statement.lines[:j], nudged, *statement.lines[j + 1 :])
    statements = list(fs.statements)
    statements[i] = statement.model_copy(update={"lines": lines})
    tampered = fs.model_copy(update={"statements": tuple(statements)})
    assert not gate_ties_to_tb(tb, mappings, tampered, IFRS).passed


@settings(max_examples=200, deadline=None)
@given(balanced_tb_and_mappings())
def test_profit_is_income_minus_expenses(
    data: tuple[TrialBalance, list[MappingDecision]],
) -> None:
    tb, mappings = data
    fs = build_statements(tb, mappings, IFRS)
    rows = {r.account_code: r for r in tb.rows}
    expected = -sum(
        (
            rows[m.account.code].debit - rows[m.account.code].credit
            for m in mappings
            if m.target_line_id in PL_LEAVES
        ),
        D(0),
    )
    assert fs.profit == expected
