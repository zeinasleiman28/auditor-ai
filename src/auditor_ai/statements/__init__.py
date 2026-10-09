"""Statements: deterministic assembly of draft financial statements.

Implemented:

* ``build_statements``: aggregate TB rows into taxonomy lines, apply sign
  conventions, subtotals and computed figures from taxonomy data (not code),
  and keep for every line the TB accounts that compose it (traceability).

* Six release gates (``gates``), each recomputing from the TB and mappings
  independently of the builder; any failure blocks release.

Planned: the release pipeline (this step), export (step 8).
Numbers are never "fixed" to make them tie; failures are reported.
"""

from auditor_ai.statements.builder import BuildError, build_statements
from auditor_ai.statements.gates import (
    GateReport,
    GateResult,
    PriorYear,
    gate_balance_sheet_balances,
    gate_mapping_coverage,
    gate_mappings_final,
    gate_tb_balanced,
    gate_ties_to_tb,
    gate_yoy_changes,
    run_gates,
)
from auditor_ai.statements.models import (
    BuiltStatement,
    FinancialStatements,
    StatementFigure,
    StatementLine,
)

__all__ = [
    "BuildError",
    "BuiltStatement",
    "FinancialStatements",
    "GateReport",
    "GateResult",
    "PriorYear",
    "StatementFigure",
    "StatementLine",
    "build_statements",
    "gate_balance_sheet_balances",
    "gate_mapping_coverage",
    "gate_mappings_final",
    "gate_tb_balanced",
    "gate_ties_to_tb",
    "gate_yoy_changes",
    "run_gates",
]
