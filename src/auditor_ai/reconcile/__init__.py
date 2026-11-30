"""Reconciliation: prove that an import equals its source file (``auditor-ai reconcile``).

``source`` reads the file a second time with its own code, ``check`` compares that reading
with what the import produced, ``command`` runs the import, the check and writes the report.
Only ``command`` may touch ``auditor_ai.ingest``.
"""

from auditor_ai.reconcile.command import add_parser as add_reconcile_parser
from auditor_ai.reconcile.command import reconcile_command

__all__ = ["add_reconcile_parser", "reconcile_command"]
