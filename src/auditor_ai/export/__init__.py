"""Export: presentation copies of released statements.

* ``excel``: one workbook with a sheet per statement, the computed figures,
  the mappings the statements were built from, and the ingest notes. Every
  text cell is neutralised against formula injection (``safe_text``).

The authoritative figures stay in ``FinancialStatements``; an export is a copy
for the reviewer. PDF export is planned.
"""

from auditor_ai.export.excel import FORMULA_TRIGGERS, export_excel, safe_text, workbook_bytes

__all__ = ["FORMULA_TRIGGERS", "export_excel", "safe_text", "workbook_bytes"]
