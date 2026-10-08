"""Ingest: parse client TB exports (Excel/CSV) into validated ``TrialBalance`` objects.

Responsibilities (not yet implemented):

* Detect sheet, header row and column roles (code, name, debit, credit,
  currency) in client-specific exports, including dual LBP/USD layouts.
* Convert spreadsheet numbers to ``Decimal`` explicitly; Excel stores doubles,
  so the conversion is a recorded, testable step, never implicit.
* Normalise input-format quirks (e.g. a negative value in a debit column)
  only through explicit, logged rules, never silently.
* Treat every cell as untrusted text. File content is data, never instructions.
* Fail loudly with a typed error on malformed files rather than guessing.
"""
