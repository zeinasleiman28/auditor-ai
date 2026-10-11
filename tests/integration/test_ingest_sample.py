"""The synthetic sample TB, from file to statements ready for sign-off."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.ingest import IngestOptions, load_trial_balance
from auditor_ai.statements import try_release
from auditor_ai.taxonomy import Taxonomy

pytestmark = pytest.mark.integration

SAMPLE = Path(__file__).parents[2] / "data" / "synthetic" / "tb_small_usd.csv"


def load_sample() -> TrialBalance:
    result = load_trial_balance(
        SAMPLE,
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    )
    return result.trial_balance


def test_ingesting_the_sample_csv_reproduces_the_step_2_fixture(sample_tb: TrialBalance) -> None:
    assert load_sample() == sample_tb


def test_sample_ingest_notes() -> None:
    result = load_trial_balance(
        SAMPLE,
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    )
    assert [(n.row, n.message) for n in result.notes] == [
        (None, "CSV delimiter: comma"),
        (3, "header found on row 3; the rows above it were skipped"),
        (23, "totals row skipped; it matches the sum of the account rows"),
    ]


def test_sample_from_file_is_ready_for_sign_off_with_exact_figures(
    sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    result = try_release(load_sample(), sample_mappings, ifrs)
    assert result.ready_for_sign_off, result.report.failures
    assert result.statements is not None
    lines = result.statements.lines_by_id()
    assert lines["sofp.assets"].amount == Decimal("135000.00")
    assert lines["sofp.liabilities"].amount == Decimal("31000.00")
    assert result.statements.profit == Decimal("44000.00")
    assert result.statements.equity_including_profit == Decimal("104000.00")
