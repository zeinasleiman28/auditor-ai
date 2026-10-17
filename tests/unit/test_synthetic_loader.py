"""Unit tests for reading truth files and checking them against taxonomy and TB."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from auditor_ai.config import Settings
from auditor_ai.domain import MappingSource, MappingStatus, TrialBalance, TrialBalanceRow
from auditor_ai.synthetic import (
    TRUTH_SUFFIX,
    FixtureError,
    FixtureTruth,
    check_against_taxonomy,
    check_against_trial_balance,
    discover_truths,
    load_truth,
    mapping_decisions,
)
from auditor_ai.taxonomy import Taxonomy

D = Decimal

TRUTH: dict[str, Any] = {
    "name": "tb_demo",
    "description": "two accounts and a dormant one",
    "provenance": "written by hand for this test; no client data",
    "file": "tb_demo.csv",
    "entity": "Demo SAL",
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "mappings": {"512": "sofp.cash_and_cash_equivalents", "101": "sofp.issued_capital"},
    "unmapped": ["999"],
    "outcome": "ready",
    "figures": {
        "assets": "100.00",
        "liabilities": "0.00",
        "profit": "0.00",
        "equity_including_profit": "100.00",
    },
}


def write_truth(
    directory: Path, data: dict[str, Any] | str, name: str = "tb_demo", data_file: bool = True
) -> Path:
    path = directory / f"{name}{TRUTH_SUFFIX}"
    text = data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True)
    path.write_text(text, encoding="utf-8")
    if data_file:
        (directory / "tb_demo.csv").write_text("code,name,debit,credit\n", encoding="utf-8")
    return path


def demo_tb(**overrides: Any) -> TrialBalance:
    rows = {
        "512": TrialBalanceRow(
            account_code="512", account_name="Bank", debit="100", credit="0", currency="USD"
        ),
        "101": TrialBalanceRow(
            account_code="101", account_name="Capital", debit="0", credit="100", currency="USD"
        ),
        "999": TrialBalanceRow(
            account_code="999", account_name="Dormant", debit="0", credit="0", currency="USD"
        ),
    }
    rows.update(overrides)
    return TrialBalance(
        entity="Demo SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=tuple(rows.values()),
    )


# --- load_truth ---------------------------------------------------------------------


def test_truth_file_round_trips(tmp_path: Path) -> None:
    truth = load_truth(write_truth(tmp_path, TRUTH))
    assert truth == FixtureTruth.model_validate(TRUTH)


def test_duplicate_yaml_key_is_rejected(tmp_path: Path) -> None:
    text = yaml.safe_dump(TRUTH) + "outcome: blocked\n"
    with pytest.raises(FixtureError, match="duplicate key 'outcome'"):
        load_truth(write_truth(tmp_path, text))


def test_invalid_yaml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match="invalid YAML"):
        load_truth(write_truth(tmp_path, "name: [unclosed\n"))


def test_top_level_must_be_a_mapping(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match="top level must be a mapping, got list"):
        load_truth(write_truth(tmp_path, "- a\n- b\n"))


def test_invalid_truth_is_a_fixture_error(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match="invalid truth file"):
        load_truth(write_truth(tmp_path, {**TRUTH, "mappings": {701: "pl.revenue"}}))


def test_name_must_match_the_file_name(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match="name 'tb_demo' does not match the file name"):
        load_truth(write_truth(tmp_path, TRUTH, name="tb_other"))


def test_data_file_must_exist_next_to_the_truth(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match=r"data file 'tb_demo\.csv' not found"):
        load_truth(write_truth(tmp_path, TRUTH, data_file=False))


def test_missing_truth_file(tmp_path: Path) -> None:
    with pytest.raises(FixtureError, match="cannot read truth file"):
        load_truth(tmp_path / f"nope{TRUTH_SUFFIX}")


def test_discover_truths_is_sorted_and_ignores_other_files(tmp_path: Path) -> None:
    for name in ("tb_b", "tb_a"):
        (tmp_path / f"{name}{TRUTH_SUFFIX}").write_text("", encoding="utf-8")
    (tmp_path / "tb_c.yaml").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text("", encoding="utf-8")
    found = discover_truths(tmp_path)
    assert [p.name for p in found] == [f"tb_a{TRUTH_SUFFIX}", f"tb_b{TRUTH_SUFFIX}"]
    assert discover_truths(settings=Settings(_env_file=None, synthetic_dir=tmp_path)) == found


def test_committed_fixture_directory_is_the_default() -> None:
    assert discover_truths(settings=Settings(_env_file=None)) == sorted(
        Path("data/synthetic").glob(f"*{TRUTH_SUFFIX}")
    )


# --- check_against_taxonomy -----------------------------------------------------------


def test_valid_truth_passes_the_taxonomy_check(ifrs: Taxonomy) -> None:
    truth = FixtureTruth.model_validate(
        {
            **TRUTH,
            "acceptable": {"101": ["sofp.other_reserves"]},
            # A proposal may point at a subtotal: that is a wrong proposal to catch.
            "proposals": {"512": {"line": "sofp.assets"}},
            "prior_year": "tb_prior",
            "acknowledged": ["pl.revenue"],
        }
    )
    check_against_taxonomy(truth, ifrs)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"mappings": {"512": "sofp.assets", "101": "sofp.issued_capital"}},
            "512 -> 'sofp.assets' is not a leaf line",
        ),
        (
            {"mappings": {"512": "sofp.nope", "101": "sofp.issued_capital"}},
            "512 -> 'sofp.nope' is not a leaf line",
        ),
        (
            {"acceptable": {"101": ["sofp.equity_before_profit"]}},
            "acceptable 101 -> 'sofp.equity_before_profit' is not a leaf line",
        ),
        ({"proposals": {"512": {"line": "pl.nope"}}}, "proposal 512 -> 'pl.nope' is not a line"),
        ({"prior_year": "tb_prior", "acknowledged": ["pl.nope"]}, "'pl.nope' is not a line"),
        ({"prior_year": "tb_prior", "unacknowledged_moves": ["x.y"]}, "'x.y' is not a line"),
    ],
)
def test_lines_unknown_to_the_taxonomy_are_rejected(
    ifrs: Taxonomy, overrides: dict[str, Any], message: str
) -> None:
    truth = FixtureTruth.model_validate({**TRUTH, **overrides})
    with pytest.raises(FixtureError, match=f"tb_demo vs taxonomy 'ifrs_full': .*{message}"):
        check_against_taxonomy(truth, ifrs)


# --- check_against_trial_balance -----------------------------------------------------


def test_truth_that_covers_every_account_passes() -> None:
    check_against_trial_balance(FixtureTruth.model_validate(TRUTH), demo_tb())


def test_account_missing_from_truth_is_reported() -> None:
    truth = FixtureTruth.model_validate({**TRUTH, "unmapped": []})
    with pytest.raises(
        FixtureError, match="999 is in the trial balance but neither mapped nor unmapped"
    ):
        check_against_trial_balance(truth, demo_tb())


def test_truth_account_missing_from_tb_is_reported() -> None:
    truth = FixtureTruth.model_validate({**TRUTH, "unmapped": ["999", "777"]})
    with pytest.raises(FixtureError, match="777 is not in the trial balance"):
        check_against_trial_balance(truth, demo_tb())


def test_unmapped_account_with_a_balance_is_reported() -> None:
    dormant = TrialBalanceRow(
        account_code="999", account_name="Not dormant", debit="5", credit="5", currency="USD"
    )
    truth = FixtureTruth.model_validate(TRUTH)
    check_against_trial_balance(truth, demo_tb(**{"999": dormant}))  # equal columns: no balance
    moving = TrialBalanceRow(
        account_code="999", account_name="Moving", debit="5", credit="0", currency="USD"
    )
    bank = TrialBalanceRow(
        account_code="512", account_name="Bank", debit="95", credit="0", currency="USD"
    )
    with pytest.raises(FixtureError, match=r"unmapped 999 has a balance \(debit 5, credit 0\)"):
        check_against_trial_balance(truth, demo_tb(**{"999": moving, "512": bank}))


# --- mapping_decisions ---------------------------------------------------------------


def test_truth_becomes_approved_human_decisions_named_from_the_tb() -> None:
    decisions = mapping_decisions(FixtureTruth.model_validate(TRUTH), demo_tb())
    assert [(d.account.code, d.account.name, d.target_line_id) for d in decisions] == [
        ("512", "Bank", "sofp.cash_and_cash_equivalents"),
        ("101", "Capital", "sofp.issued_capital"),
    ]
    assert all(
        d.source is MappingSource.HUMAN and d.status is MappingStatus.APPROVED for d in decisions
    )
    assert all(d.confidence == 1.0 for d in decisions)


def test_proposals_become_untriaged_agent_decisions() -> None:
    truth = FixtureTruth.model_validate(
        {**TRUTH, "proposals": {"512": {"line": "pl.revenue", "confidence": 0.8}}}
    )
    by_code = {d.account.code: d for d in mapping_decisions(truth, demo_tb())}
    proposal = by_code["512"]
    assert proposal.target_line_id == "pl.revenue"
    assert proposal.confidence == 0.8
    assert proposal.source is MappingSource.AGENT
    assert proposal.status is MappingStatus.PROPOSED
    assert proposal.flags == ()
    assert by_code["101"].status is MappingStatus.APPROVED
