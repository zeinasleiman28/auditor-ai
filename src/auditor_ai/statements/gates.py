"""Release gates. Any failure blocks release of the statements.

Each gate recomputes from the trial balance and the mappings instead of
trusting the builder. ``ties_to_tb`` in particular evaluates every line and
computed figure from flattened leaf coefficients (``Taxonomy.expand``) applied
to TB nets, a different path from the builder's recursive walk, so a builder
bug is caught here rather than released.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from auditor_ai.config import get_settings
from auditor_ai.domain import FINAL_STATUSES, MappingDecision, TrialBalance
from auditor_ai.domain.money import to_minor_unit
from auditor_ai.statements.models import FinancialStatements
from auditor_ai.taxonomy import Sign, Taxonomy

ZERO = Decimal(0)


class GateResult(BaseModel):
    """The outcome of one gate, with human-readable reasons when it fails."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    gate: str
    passed: bool
    details: tuple[str, ...] = ()


class GateReport(BaseModel):
    """All gate outcomes for one release attempt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    results: tuple[GateResult, ...]

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.results)

    @property
    def failures(self) -> tuple[GateResult, ...]:
        return tuple(result for result in self.results if not result.passed)


def _result(gate: str, details: Sequence[str]) -> GateResult:
    return GateResult(gate=gate, passed=not details, details=tuple(details))


def _rounded(value: Decimal, fs: FinancialStatements) -> Decimal:
    return to_minor_unit(value, fs.currency)


# --- 1. tb_balanced ----------------------------------------------------------


def gate_tb_balanced(tb: TrialBalance) -> GateResult:
    """Total debits equal total credits, to the minor unit, in every currency."""
    diff: dict[str, Decimal] = {}
    for row in tb.rows:
        diff[row.currency] = diff.get(row.currency, ZERO) + row.debit - row.credit
    details = [
        f"{currency}: debits - credits = {to_minor_unit(d, currency)}"
        for currency, d in sorted(diff.items())
        if to_minor_unit(d, currency) != 0
    ]
    return _result("tb_balanced", details)


# --- 2. mapping_coverage -----------------------------------------------------


def gate_mapping_coverage(tb: TrialBalance, mappings: Sequence[MappingDecision]) -> GateResult:
    """Every non-zero account is mapped exactly once; no mapping names an unknown account.

    Zero-balance accounts may stay unmapped: they cannot change any figure.
    """
    counts = Counter(m.account.code for m in mappings)
    rows = {row.account_code: row for row in tb.rows}
    details = [f"mapped {n} times: {code}" for code, n in sorted(counts.items()) if n > 1]
    details += [
        f"mapping for unknown account: {code}" for code in sorted(counts) if code not in rows
    ]
    details += [
        f"unmapped account: {code}"
        for code, row in sorted(rows.items())
        if code not in counts and row.debit != row.credit
    ]
    return _result("mapping_coverage", details)


# --- 3. mappings_final -------------------------------------------------------


def gate_mappings_final(mappings: Sequence[MappingDecision]) -> GateResult:
    """Nothing is untriaged, waiting for the accountant, or rejected."""
    details = [
        f"{m.account.code}: status {m.status}" for m in mappings if m.status not in FINAL_STATUSES
    ]
    return _result("mappings_final", details)


# --- 4. ties_to_tb -----------------------------------------------------------


class _Recompute:
    """Expected amounts and account lists, straight from TB rows and mappings."""

    def __init__(
        self, tb: TrialBalance, mappings: Sequence[MappingDecision], taxonomy: Taxonomy
    ) -> None:
        self.taxonomy = taxonomy
        rows = {row.account_code: row for row in tb.rows}
        self.codes_by_leaf: dict[str, list[str]] = {}
        self.presented_by_leaf: dict[str, Decimal] = {}
        self.net_by_code: dict[str, Decimal] = {}
        for m in mappings:
            row = rows.get(m.account.code)
            if row is None:
                continue  # reported by mapping_coverage and by the line checks
            net = row.debit - row.credit
            self.net_by_code[m.account.code] = net
            leaf = m.target_line_id
            presented = net if taxonomy.sign_of(leaf) is Sign.DEBIT else -net
            self.codes_by_leaf.setdefault(leaf, []).append(m.account.code)
            self.presented_by_leaf[leaf] = self.presented_by_leaf.get(leaf, ZERO) + presented

    def amount(self, item_id: str) -> Decimal:
        return sum(
            (
                n * self.presented_by_leaf.get(leaf, ZERO)
                for leaf, n in self.taxonomy.expand(item_id).items()
            ),
            ZERO,
        )

    def codes(self, line_id: str) -> tuple[str, ...]:
        leaves = self.taxonomy.expand(line_id)
        return tuple(sorted(c for leaf in leaves for c in self.codes_by_leaf.get(leaf, [])))


def _check_lines(fs: FinancialStatements, expected: _Recompute) -> list[str]:
    details = []
    presented = fs.lines_by_id()
    for line in expected.taxonomy.lines_by_id().values():
        codes = expected.codes(line.id)
        shown = presented.get(line.id)
        if shown is None:
            if codes:
                details.append(
                    f"{line.id}: missing from statements (TB accounts {', '.join(codes)})"
                )
            continue
        if shown.account_codes != codes:
            details.append(
                f"{line.id}: shows accounts {', '.join(shown.account_codes) or '-'}, "
                f"mappings give {', '.join(codes) or '-'}"
            )
        want = expected.amount(line.id)
        if _rounded(shown.amount, fs) != _rounded(want, fs):
            details.append(f"{line.id}: shows {shown.amount}, TB gives {want}")
    unknown = sorted(set(presented) - set(expected.taxonomy.lines_by_id()))
    details += [f"{line_id}: not a line of the taxonomy" for line_id in unknown]
    return details


def _check_accounts_once(fs: FinancialStatements, expected: _Recompute) -> list[str]:
    leaf_ids = {i for i, line in expected.taxonomy.lines_by_id().items() if line.sign is not None}
    seen = Counter(
        code
        for line in fs.lines_by_id().values()
        if line.line_id in leaf_ids
        for code in line.account_codes
    )
    details = [f"{code} appears on {n} lines" for code, n in sorted(seen.items()) if n > 1]
    details += [
        f"{code} mapped but missing from statements"
        for code in sorted(expected.net_by_code)
        if code not in seen
    ]
    return details


def _check_figures(fs: FinancialStatements, expected: _Recompute) -> list[str]:
    details = []
    shown = fs.figures_by_id()
    for figure_id in expected.taxonomy.computed_by_id():
        want = expected.amount(figure_id)
        if figure_id not in shown:
            details.append(f"{figure_id}: missing from statements (TB gives {want})")
        elif _rounded(shown[figure_id].amount, fs) != _rounded(want, fs):
            details.append(f"{figure_id}: shows {shown[figure_id].amount}, TB gives {want}")
    return details


def _check_profit_and_equity(fs: FinancialStatements, expected: _Recompute) -> list[str]:
    link = expected.taxonomy.profit_to_equity
    if link is None:
        return ["taxonomy declares no profit_to_equity; profit cannot be checked"]
    statement = next(
        s for s in expected.taxonomy.statements if link.profit in {f.id for f in s.computed}
    )
    profit_leaves = {line.id for line in statement.lines if line.sign is not None}
    # Income - expenses straight from TB nets: credits are income, debits expenses.
    profit = -sum(
        (
            expected.net_by_code[code]
            for leaf in profit_leaves
            for code in expected.codes_by_leaf.get(leaf, [])
        ),
        ZERO,
    )
    details = []
    if _rounded(fs.profit, fs) != _rounded(profit, fs):
        details.append(f"profit shows {fs.profit}, TB income - expenses gives {profit}")
    equity = expected.amount(link.equity) + profit
    if _rounded(fs.equity_including_profit, fs) != _rounded(equity, fs):
        details.append(
            f"equity including profit shows {fs.equity_including_profit}, TB gives {equity}"
        )
    return details


def gate_ties_to_tb(
    tb: TrialBalance,
    mappings: Sequence[MappingDecision],
    fs: FinancialStatements,
    taxonomy: Taxonomy,
) -> GateResult:
    """Every line and computed figure equals its TB accounts to the minor unit; no account is
    lost or duplicated; profit equals TB income - expenses; equity includes it."""
    expected = _Recompute(tb, mappings, taxonomy)
    details = _check_lines(fs, expected)
    details += _check_accounts_once(fs, expected)
    details += _check_figures(fs, expected)
    details += _check_profit_and_equity(fs, expected)
    return _result("ties_to_tb", details)


# --- 5. assets_eq_liabilities_plus_equity ------------------------------------


def gate_balance_sheet_balances(fs: FinancialStatements, taxonomy: Taxonomy) -> GateResult:
    """Assets (debit leaves) = liabilities and equity (credit leaves) + profit."""
    link = taxonomy.profit_to_equity
    if link is None:
        return _result(
            "assets_eq_liabilities_plus_equity", ["taxonomy declares no profit_to_equity"]
        )
    statement = next(s for s in taxonomy.statements if link.equity in {line.id for line in s.lines})
    leaves = {line.id: line.sign for line in statement.lines if line.sign is not None}
    shown = fs.lines_by_id()
    assets = sum(
        (shown[i].amount for i, s in leaves.items() if s is Sign.DEBIT and i in shown), ZERO
    )
    claims = sum(
        (shown[i].amount for i, s in leaves.items() if s is Sign.CREDIT and i in shown), ZERO
    )
    diff = to_minor_unit(assets - claims - fs.profit, fs.currency)
    details = [] if diff == 0 else [f"A - (L + E) = {diff}"]
    return _result("assets_eq_liabilities_plus_equity", details)


# --- 6. yoy_changes ----------------------------------------------------------


@dataclass(frozen=True)
class PriorYear:
    """Last period's statements and the moves the accountant has acknowledged."""

    statements: FinancialStatements
    acknowledged: frozenset[str] = frozenset()


def gate_yoy_changes(
    fs: FinancialStatements,
    prior: PriorYear | None,
    taxonomy: Taxonomy,
    threshold: Decimal | None = None,
) -> GateResult:
    """Leaf lines moving more than ``threshold`` vs prior year need acknowledgement.

    ``threshold`` defaults to ``get_settings().yoy_change_threshold``. A line that
    appears or disappears counts as a large move. Skipped when there is no prior year.
    """
    if prior is None:
        return GateResult(gate="yoy_changes", passed=True, details=("no prior year: skipped",))
    limit = get_settings().yoy_change_threshold if threshold is None else threshold
    leaves = [i for i, line in taxonomy.lines_by_id().items() if line.sign is not None]
    now, before = fs.lines_by_id(), prior.statements.lines_by_id()
    details = []
    for line_id in leaves:
        cur = now[line_id].amount if line_id in now else ZERO
        prev = before[line_id].amount if line_id in before else ZERO
        change = cur - prev
        if change == 0 or line_id in prior.acknowledged:
            continue
        if prev == 0 or abs(change) / abs(prev) > limit:
            details.append(f"{line_id}: {prev} -> {cur} (not acknowledged)")
    return _result("yoy_changes", details)


# --- All gates ---------------------------------------------------------------


def run_gates(  # noqa: PLR0913  (six distinct inputs; a parameter object would add nothing)
    tb: TrialBalance,
    mappings: Sequence[MappingDecision],
    fs: FinancialStatements | None,
    taxonomy: Taxonomy,
    prior: PriorYear | None = None,
    *,
    build_error: str | None = None,
) -> GateReport:
    """Run every gate. Statements that could not be built fail ``statements_built``.

    ``build_error`` is the builder's reason, shown as the gate's detail so the
    reviewer learns why (for example a two-currency TB pointing to ADR 0004).
    """
    results = [
        gate_tb_balanced(tb),
        gate_mapping_coverage(tb, mappings),
        gate_mappings_final(mappings),
    ]
    if fs is None:
        detail = build_error or "not built"
        results.append(GateResult(gate="statements_built", passed=False, details=(detail,)))
    else:
        results += [
            gate_ties_to_tb(tb, mappings, fs, taxonomy),
            gate_balance_sheet_balances(fs, taxonomy),
            gate_yoy_changes(fs, prior, taxonomy),
        ]
    return GateReport(results=tuple(results))
