"""Statements: deterministic assembly of draft financial statements.

Implemented:

* ``build_statements``: aggregate TB rows into taxonomy lines, apply sign
  conventions, subtotals and computed figures from taxonomy data (not code),
  and keep for every line the TB accounts that compose it (traceability).

Planned: release gates and the release pipeline (this step), export (step 8).
Numbers are never "fixed" to make them tie; failures are reported.
"""

from auditor_ai.statements.builder import BuildError, build_statements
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
    "StatementFigure",
    "StatementLine",
    "build_statements",
]
