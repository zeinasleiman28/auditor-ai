"""The rules-only row and the "accept on agreement" figures (``evals/agreement.py``): what
the deterministic sources map with no model, and what automatic acceptance would change,
computed from a run's decisions. The flag itself is not built and stays off."""

import io
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.config import Settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.evals import runner as runner_module
from auditor_ai.evals.agreement import (
    AutoAccept,
    SecondSources,
    auto_accept,
    only_line,
    rule_decisions,
    summed,
)
from auditor_ai.evals.metrics import score_fixture
from auditor_ai.evals.runner import (
    EXIT_OK,
    main,
    oracle_per_fixture,
    run_evals,
    run_prior_year,
    run_rules,
)
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules
from auditor_ai.taxonomy import load_framework

INVENTORIES = "sofp.inventories"
CASH = "sofp.cash_and_cash_equivalents"


@pytest.fixture(autouse=True)
def error_files_go_to_a_scratch_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "ERRORS_DIR", tmp_path / "errors")


@pytest.fixture(scope="module")
def rules() -> ChartRules:
    settings = Settings(_env_file=None)
    return ChartRules.load(load_framework("ifrs_full", settings), settings=settings)


def decision(
    code: str,
    line: str,
    flags: tuple[str, ...] = (FIRST_SIGHT_FLAG,),
    source: MappingSource = MappingSource.AGENT,
) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=f"account {code}"),
        target_line_id=line,
        confidence=0.95,
        rationale="r",
        source=source,
        status=MappingStatus.NEEDS_REVIEW if flags else MappingStatus.AUTO_PASSED,
        flags=flags,
    )


def test_only_a_class_with_one_line_has_a_rule(rules: ChartRules) -> None:
    assert only_line(rules, "311") == INVENTORIES
    assert only_line(rules, "512") is None  # class 5 allows three lines
    assert only_line(rules, "911") is None  # outside the chart


def test_rule_decisions_cover_each_single_line_account_once(rules: ChartRules) -> None:
    rows = [("311", "Goods", "100", "0"), ("512", "Bank", "0", "40"), ("371", "Stock", "0", "60")]
    rows.append(("311", "Goods, second line", "0", "0"))
    tb = TrialBalance(
        entity="Synthetic SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=tuple(
            TrialBalanceRow(
                account_code=code,
                account_name=name,
                debit=Decimal(debit),
                credit=Decimal(credit),
                currency="USD" if name != "Goods, second line" else "LBP",
            )
            for code, name, debit, credit in rows
        ),
    )
    proposed = rule_decisions(tb, rules, skip=frozenset({"371"}))
    assert [(d.account.code, d.target_line_id, d.source) for d in proposed] == [
        ("311", INVENTORIES, MappingSource.RULE)
    ]


def test_agreement_accepts_only_what_a_rule_and_another_source_both_say(
    rules: ChartRules,
) -> None:
    truth = {"311": INVENTORIES, "312": INVENTORIES, "313": INVENTORIES, "512": CASH}
    truth |= {"321": "sofp.trade_receivables"}  # a stock account that is not inventory
    triaged = [
        decision("311", INVENTORIES),  # agrees with the rule: accepted
        decision("312", INVENTORIES, flags=(FIRST_SIGHT_FLAG, "material balance")),  # flagged
        decision("313", INVENTORIES, source=MappingSource.RULE),  # a rule agrees with nobody
        decision("512", CASH),  # no single-line rule for class 5
        decision("321", INVENTORIES),  # agrees with the rule, and is wrong
    ]
    score = score_fixture("f", truth, {}, triaged, frozenset())
    result = auto_accept(score, truth, {}, triaged, SecondSources(rules))
    assert result == AutoAccept(
        accounts=5, load_off=5, undetected_off=1, accepted_on=2, wrong_accepted_on=1
    )
    assert result.load_on == 3
    assert result.as_dict()["review_load_on"] == pytest.approx(0.6)
    assert summed([result, result]).accepted_on == 4
    empty = AutoAccept(0, 0, 0, 0, 0).as_dict()
    assert empty["review_load_off"] is None


def test_the_flag_changes_nothing_that_is_already_accepted(rules: ChartRules) -> None:
    truth = {"311": INVENTORIES}
    triaged = [decision("311", INVENTORIES, flags=())]  # already accepted automatically
    score = score_fixture("f", truth, {}, triaged, frozenset())
    assert auto_accept(score, truth, {}, triaged, SecondSources(rules)).accepted_on == 0


def test_last_periods_line_is_a_second_source_but_not_for_itself(rules: ChartRules) -> None:
    truth = {"512": CASH, "531": CASH, "311": INVENTORIES}
    saved = {"512": CASH, "531": CASH, "311": INVENTORIES}
    triaged = [
        decision("512", CASH),  # the model and last period agree: accepted
        decision("531", CASH, source=MappingSource.PRIOR_YEAR),  # last period alone
        decision("311", INVENTORIES, source=MappingSource.RULE),  # the rule and last period
    ]
    score = score_fixture("f", truth, {}, triaged, frozenset())
    result = auto_accept(score, truth, {}, triaged, SecondSources(rules, saved))
    assert (result.accepted_on, result.wrong_accepted_on) == (2, 0)


def test_the_rules_only_row_maps_what_needs_no_model() -> None:
    report = run_rules(Settings(_env_file=None))
    t = report.totals
    assert (report.client, report.prompt_version) == ("rules", "none")
    assert (
        t.accounts
        == run_evals(
            oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None)
        ).totals.accounts
    )
    assert 0 < t.proposed < t.accounts  # some accounts, never all: the rest need the model
    assert t.correct == t.proposed  # what the deterministic sources say is right
    assert t.undetected_errors == 0
    assert t.unproposed == t.accounts - t.proposed
    assert report.total_usage.input_tokens == 0
    by_name = {f.score.name: f.score for f in report.fixtures}
    # The second year of the pair reuses last year's approved mappings.
    assert (
        by_name["tb_current_year_2025"].proposed
        == run_prior_year(Settings(_env_file=None)).totals.proposed
    )
    assert set(t.split_accounts) == {"dev", "held_out"}


def test_every_report_carries_the_figures_off_and_on(tmp_path: Path) -> None:
    out = io.StringIO()
    target = tmp_path / "rules.json"
    assert main(["--client", "rules", "--out", str(target)], out=out, err=io.StringIO()) == EXIT_OK
    assert "accept on agreement review load off" in out.getvalue()
    data = json.loads(target.read_text(encoding="utf-8"))
    figures = data["auto_accept"]
    assert figures["accounts"] == data["totals"]["accounts"]
    assert figures["review_load_off"] == data["totals"]["review_load"]
    assert figures["review_load_on"] <= figures["review_load_off"]
    oracle = run_evals(oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None))
    perfect = oracle.to_dict()["auto_accept"]
    assert perfect["wrong_accepted_on"] == 0  # a perfect model never agrees wrongly
    assert perfect["accepted_on"] > 0  # the pair's second year: the model and last period agree
    assert perfect["review_load_on"] < perfect["review_load_off"]


def test_a_dataset_without_the_two_year_pair_has_no_saved_lines(tmp_path: Path) -> None:
    source = Path(__file__).parents[2] / "data" / "synthetic"
    for name in ("tb_small_usd.csv", "tb_small_usd.truth.yaml", "dataset.yaml"):
        (tmp_path / name).write_bytes((source / name).read_bytes())
    report = run_evals(
        oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None), directory=tmp_path
    )
    assert report.to_dict()["auto_accept"]["accepted_on"] == 0
