"""Every synthetic fixture in ``data/synthetic``, from file to its recorded outcome.

A fixture is discovered by its ``*.truth.yaml`` sidecar. The test ingests the
file with the sidecar's options, feeds the sidecar's mappings (approved, or
untriaged proposals where it says so) through triage and the release gates,
and compares what happened with what the sidecar promised: an ingest error,
a blocked release naming its gates, or statements with exact headline figures.
"""

import runpy
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.domain import MappingDecision
from auditor_ai.ingest import IngestError, IngestResult, load_trial_balance
from auditor_ai.mapping import ChartRules
from auditor_ai.statements import PriorYear, ReleaseResult, triage_all, try_release
from auditor_ai.synthetic import (
    TRUTH_SUFFIX,
    FixtureTruth,
    Outcome,
    check_against_taxonomy,
    check_against_trial_balance,
    discover_truths,
    load_truth,
    mapping_decisions,
)
from auditor_ai.taxonomy import Taxonomy

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
TRUTHS = discover_truths(FIXTURES)
DATA_SUFFIXES = {".csv", ".xlsx", ".xlsm"}


def fixture_id(path: Path) -> str:
    return path.name.removesuffix(TRUTH_SUFFIX)


@pytest.fixture(scope="module")
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.for_taxonomy(ifrs)


def ingest(truth: FixtureTruth, path: Path) -> IngestResult:
    return load_trial_balance(
        path.parent / truth.file,
        entity=truth.entity,
        period_start=truth.period_start,
        period_end=truth.period_end,
        options=truth.ingest.options(),
    )


def prior_year(
    truth: FixtureTruth, path: Path, ifrs: Taxonomy, rules: ChartRules
) -> PriorYear | None:
    """Release the fixture named as prior year and hand its statements over."""
    if truth.prior_year is None:
        return None
    prior_path = path.parent / f"{truth.prior_year}{TRUTH_SUFFIX}"
    prior_truth = load_truth(prior_path)
    assert prior_truth.outcome is Outcome.READY, "a prior year must itself release"
    _, _, released = release(prior_truth, prior_path, ifrs, rules)
    assert released.statements is not None, released.report.failures
    return PriorYear(statements=released.statements, acknowledged=frozenset(truth.acknowledged))


def release(
    truth: FixtureTruth,
    path: Path,
    ifrs: Taxonomy,
    rules: ChartRules,
    prior: PriorYear | None = None,
) -> tuple[IngestResult, list[MappingDecision], ReleaseResult]:
    result = ingest(truth, path)
    tb = result.trial_balance
    check_against_trial_balance(truth, tb)
    decisions = triage_all(tb, mapping_decisions(truth, tb), rules)
    return result, decisions, try_release(tb, decisions, ifrs, prior)


def assert_substrings(expected: tuple[str, ...], actual: list[str], what: str) -> None:
    for text in expected:
        assert any(text in item for item in actual), f"{what}: {text!r} not in {actual}"


# --- The fixture set ------------------------------------------------------------------


def test_fixtures_are_discovered() -> None:
    assert FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}" in TRUTHS


def test_every_data_file_has_a_truth_and_vice_versa() -> None:
    data_files = {p.name for p in FIXTURES.iterdir() if p.suffix in DATA_SUFFIXES}
    referenced = {load_truth(path).file for path in TRUTHS}
    assert data_files == referenced


BUILD_SCRIPTS = sorted(FIXTURES.glob("build_*.py"))


@pytest.mark.parametrize("script", BUILD_SCRIPTS, ids=lambda path: path.stem)
def test_built_fixtures_rebuild_byte_for_byte(script: Path) -> None:
    # Build scripts pin timestamps so provenance is checkable, not claimed.
    module = runpy.run_path(str(script), run_name="fixture_build")
    assert module["build"]() == Path(module["TARGET"]).read_bytes()


@pytest.mark.parametrize("platform", ["win32", "linux"])
@pytest.mark.parametrize("script", BUILD_SCRIPTS, ids=lambda path: path.stem)
def test_built_fixtures_do_not_depend_on_the_platform(
    script: Path, platform: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # zipfile.ZipInfo records the host system from sys.platform unless pinned;
    # the first CI run of this file differed between Windows and Ubuntu.
    module = runpy.run_path(str(script), run_name="fixture_build")
    monkeypatch.setattr(sys, "platform", platform)
    assert module["build"]() == Path(module["TARGET"]).read_bytes()


def test_sample_truth_matches_the_conftest_fixture(sample_truth: dict[str, str]) -> None:
    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}")
    assert truth.mappings == sample_truth


# --- Every fixture reaches its recorded outcome --------------------------------------------


@pytest.mark.parametrize("path", TRUTHS, ids=fixture_id)
def test_fixture_reaches_its_recorded_outcome(
    path: Path, ifrs: Taxonomy, rules: ChartRules
) -> None:
    truth = load_truth(path)
    check_against_taxonomy(truth, ifrs)

    if truth.outcome is Outcome.INGEST_ERROR:
        with pytest.raises(IngestError) as exc_info:
            ingest(truth, path)
        assert_substrings(truth.expected_errors, list(exc_info.value.errors), "errors")
        return

    prior = prior_year(truth, path, ifrs, rules)
    result, decisions, released = release(truth, path, ifrs, rules, prior)
    assert_substrings(truth.expected_notes, [n.message for n in result.notes], "notes")
    for code, flags in truth.expected_flags.items():
        decision = next(d for d in decisions if d.account.code == code)
        assert_substrings(flags, list(decision.flags), f"flags of {code}")

    failed = {r.gate for r in released.report.failures}
    if truth.outcome is Outcome.BLOCKED:
        assert failed == set(truth.failing_gates), released.report.failures
        details = [detail for gate in released.report.failures for detail in gate.details]
        assert_substrings(truth.expected_gate_details, details, "gate details")
        assert released.statements is None
        return

    assert released.ready_for_sign_off, released.report.failures
    assert released.statements is not None
    assert truth.figures is not None
    lines = released.statements.lines_by_id()
    # A line with no mapped account is not presented; it counts as zero.
    shown = (
        lines["sofp.assets"].amount,
        lines["sofp.liabilities"].amount if "sofp.liabilities" in lines else Decimal(0),
        released.statements.profit,
        released.statements.equity_including_profit,
    )
    expected = (
        truth.figures.assets,
        truth.figures.liabilities,
        truth.figures.profit,
        truth.figures.equity_including_profit,
    )
    assert shown == expected


WITH_PRIOR_YEAR = [path for path in TRUTHS if load_truth(path).prior_year is not None]


@pytest.mark.parametrize("path", WITH_PRIOR_YEAR, ids=fixture_id)
def test_withholding_acknowledgement_blocks_on_exactly_the_recorded_moves(
    path: Path, ifrs: Taxonomy, rules: ChartRules
) -> None:
    truth = load_truth(path)
    prior = prior_year(truth, path, ifrs, rules)
    assert prior is not None
    unacknowledged = PriorYear(statements=prior.statements, acknowledged=frozenset())
    _, _, released = release(truth, path, ifrs, rules, unacknowledged)
    assert {r.gate for r in released.report.failures} == {"yoy_changes"}
    (yoy,) = released.report.failures
    reported = {detail.split(":")[0] for detail in yoy.details}
    assert reported == set(truth.unacknowledged_moves)
