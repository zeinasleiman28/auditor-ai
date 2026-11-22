"""Ingest: read client TB exports (CSV/Excel) into validated ``TrialBalance`` objects.

* ``reader``: safe file reading (size, row, column and zip caps; defusedxml;
  formulas reported, never evaluated; hidden rows and columns reported).
* ``headers``: find the header row (English, French or Arabic) and map columns.
* ``amounts``: exact ``Decimal`` amounts per ADR 0002, with explicit number
  formats and ISO 4217 minor units.
* ``loader``: ``load_trial_balance`` ties these together, reports every
  problem with its row number, and records a note for every conversion.
* ``preview``: ``preview_file`` describes every worksheet (kind, likely header
  row, first rows) for the import screen; it decides nothing.

Every cell is untrusted data, never instructions. Nothing is guessed: number
format, encoding, currency and the sign of a balance column are explicit, a
worksheet is read without being named only when it is the one candidate, and
anything ambiguous is an error. Dual-currency column layouts are out of scope
until the firm confirms its export format.
"""

from auditor_ai.ingest.amounts import ENGLISH, FRENCH_POINT, FRENCH_SPACE, NumberFormat
from auditor_ai.ingest.loader import (
    BalanceSign,
    IngestError,
    IngestNote,
    IngestOptions,
    IngestResult,
    load_trial_balance,
)
from auditor_ai.ingest.preview import FilePreview, preview_file

__all__ = [
    "ENGLISH",
    "FRENCH_POINT",
    "FRENCH_SPACE",
    "BalanceSign",
    "FilePreview",
    "IngestError",
    "IngestNote",
    "IngestOptions",
    "IngestResult",
    "NumberFormat",
    "load_trial_balance",
    "preview_file",
]
