"""Synthetic fixtures: fabricated trial balances with ground truth.

Each fixture in ``get_settings().synthetic_dir`` is a trial balance file plus a
sidecar ``<name>.truth.yaml`` that records how to ingest it, the correct
account-to-line mappings, and the outcome the pipeline must reach (an ingest
error, a blocked release, or statements with exact headline figures).

* ``models``: the ``FixtureTruth`` contract. Codes, dates and amounts must be
  quoted strings in the YAML; a bare ``701``, ``2025-01-01`` or ``1.5`` is
  rejected, never coerced.
* ``loader``: read a truth file with the duplicate-key-rejecting YAML loader,
  check it against the taxonomy and the ingested trial balance, and turn it
  into mapping decisions for the release pipeline.

Only tests and evaluations import this package; production code never does.
"""

from auditor_ai.synthetic.loader import (
    TRUTH_SUFFIX,
    FixtureError,
    check_against_taxonomy,
    check_against_trial_balance,
    discover_truths,
    load_truth,
    mapping_decisions,
)
from auditor_ai.synthetic.models import (
    ExpectedFigures,
    FixtureTruth,
    IngestSpec,
    Outcome,
    Proposal,
)

__all__ = [
    "TRUTH_SUFFIX",
    "ExpectedFigures",
    "FixtureError",
    "FixtureTruth",
    "IngestSpec",
    "Outcome",
    "Proposal",
    "check_against_taxonomy",
    "check_against_trial_balance",
    "discover_truths",
    "load_truth",
    "mapping_decisions",
]
