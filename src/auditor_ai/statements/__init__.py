"""Statements: deterministic assembly of draft financial statements.

Responsibilities (not yet implemented):

* Aggregate TB rows into taxonomy lines using approved mappings only.
* Apply sign conventions and subtotals defined in taxonomy data, not code.
* Keep, for every figure, the list of TB rows that compose it (traceability).
* Run tie-out checks (e.g. assets = liabilities + equity; net income flows to
  equity) and report failures; never "fix" numbers to make them tie.
* Export the result (format to be decided).
"""
