"""Build statements from a trial balance and mappings. Pure, deterministic code.

Sign convention: a TB row's net is ``debit - credit``. A debit leaf presents
its net; a credit leaf presents ``-net``, so every line is positive in its
normal direction. Subtotals add their children; computed figures add and
subtract lines and figures as the taxonomy declares. The TB is pre-closing,
so the profit figure is added to equity.

The builder walks the taxonomy structure. The ``ties_to_tb`` gate recomputes
the same figures along a different path (flattened leaf coefficients applied
to TB nets), so a builder bug is caught rather than released.
"""

from collections.abc import Sequence
from decimal import Decimal

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.statements.models import (
    BuiltStatement,
    FinancialStatements,
    StatementFigure,
    StatementLine,
)
from auditor_ai.taxonomy import Sign, Statement, Taxonomy

ZERO = Decimal(0)


class BuildError(ValueError):
    """The inputs cannot be turned into statements (see the message)."""


def _single_currency(tb: TrialBalance) -> str:
    currencies = sorted({row.currency for row in tb.rows})
    if len(currencies) > 1:
        raise BuildError(
            f"trial balance has more than one currency ({', '.join(currencies)}); translation "
            "is not implemented yet and no default rate is assumed "
            "(docs/adr/0004-hyperinflation-and-fx-rates.md)"
        )
    return currencies[0]


def _leaf_balances(
    tb: TrialBalance, mappings: Sequence[MappingDecision], taxonomy: Taxonomy
) -> tuple[dict[str, Decimal], dict[str, list[str]]]:
    """Net TB balance and account codes per leaf line."""
    rows = {row.account_code: row for row in tb.rows}
    lines = taxonomy.lines_by_id()
    net: dict[str, Decimal] = {}
    codes: dict[str, list[str]] = {}
    for mapping in mappings:
        code, line_id = mapping.account.code, mapping.target_line_id
        if code not in rows:
            raise BuildError(f"mapping for unknown account {code!r}")
        if line_id not in lines or lines[line_id].sign is None:
            raise BuildError(f"account {code!r} is mapped to {line_id!r}, which is not a leaf line")
        net[line_id] = net.get(line_id, ZERO) + rows[code].debit - rows[code].credit
        codes.setdefault(line_id, []).append(code)
    return net, codes


def presented_by_account(
    tb: TrialBalance, mappings: Sequence[MappingDecision], taxonomy: Taxonomy
) -> dict[str, Decimal]:
    """Each mapped account's amount as its line presents it: its net balance on a debit line,
    minus its net on a credit line. A presented line is the sum of these over its accounts
    (a subtotal's leaves share one sign), so a figure can be shown with the TB rows behind it
    (principle 2). For mappings the statements were built from: every account and line exists.
    """
    rows = {row.account_code: row for row in tb.rows}
    presented = {}
    for mapping in mappings:
        row = rows[mapping.account.code]
        net = row.debit - row.credit
        debit_line = taxonomy.sign_of(mapping.target_line_id) is Sign.DEBIT
        presented[mapping.account.code] = net if debit_line else -net
    return presented


class _Evaluator:
    """Presented amounts of lines and figures, evaluated recursively over the taxonomy."""

    def __init__(self, taxonomy: Taxonomy, leaf_net: dict[str, Decimal]) -> None:
        self._lines = taxonomy.lines_by_id()
        self._figures = taxonomy.computed_by_id()
        self._leaf_net = leaf_net

    def amount(self, item_id: str) -> Decimal:
        if item_id in self._figures:
            figure = self._figures[item_id]
            added = sum((self.amount(ref) for ref in figure.add), ZERO)
            subtracted = sum((self.amount(ref) for ref in figure.subtract), ZERO)
            return added - subtracted
        line = self._lines[item_id]
        if line.subtotal_of is not None:
            return sum((self.amount(child) for child in line.subtotal_of), ZERO)
        net = self._leaf_net.get(item_id, ZERO)
        return net if line.sign is Sign.DEBIT else -net


def _build_statement(
    statement: Statement,
    taxonomy: Taxonomy,
    evaluator: _Evaluator,
    codes: dict[str, list[str]],
) -> BuiltStatement:
    lines = []
    for line in statement.lines:
        line_codes = sorted(c for leaf in taxonomy.expand(line.id) for c in codes.get(leaf, []))
        if line_codes:  # only lines with at least one mapped account are presented
            lines.append(
                StatementLine(
                    line_id=line.id,
                    amount=evaluator.amount(line.id),
                    account_codes=tuple(line_codes),
                )
            )
    figures = tuple(
        StatementFigure(figure_id=fig.id, amount=evaluator.amount(fig.id))
        for fig in statement.computed
    )
    return BuiltStatement(statement_id=statement.id, lines=tuple(lines), figures=figures)


def build_statements(
    tb: TrialBalance, mappings: Sequence[MappingDecision], taxonomy: Taxonomy
) -> FinancialStatements:
    """Build one set of statements. Review status is not checked here; the gates do that."""
    currency = _single_currency(tb)
    link = taxonomy.profit_to_equity
    if link is None:
        raise BuildError(f"taxonomy {taxonomy.framework!r} declares no profit_to_equity")
    leaf_net, codes = _leaf_balances(tb, mappings, taxonomy)
    evaluator = _Evaluator(taxonomy, leaf_net)
    profit = evaluator.amount(link.profit)
    return FinancialStatements(
        entity=tb.entity,
        period_start=tb.period_start,
        period_end=tb.period_end,
        currency=currency,
        framework=taxonomy.framework,
        taxonomy_version=taxonomy.version,
        statements=tuple(
            _build_statement(s, taxonomy, evaluator, codes) for s in taxonomy.statements
        ),
        profit=profit,
        equity_including_profit=evaluator.amount(link.equity) + profit,
    )
