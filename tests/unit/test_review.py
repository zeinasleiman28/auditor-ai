"""Unit tests for the review package: sign-off model, release store, session and terminal."""

import io
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping import (
    FIRST_SIGHT_FLAG,
    Approval,
    ChartRules,
    MappingStore,
    save_final_mappings,
)
from auditor_ai.review import (
    ReleaseStore,
    ReleaseStoreError,
    ReviewAction,
    ReviewError,
    ReviewSession,
    SignOff,
    SignOffResult,
    TerminalReview,
    final_decisions,
    finalize_sign_off,
    read_from,
    retry_export,
    statements_digest,
)
from auditor_ai.statements import PriorYear, build_statements, triage_all
from auditor_ai.taxonomy import Taxonomy

D = Decimal
NOW = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
APPROVAL = Approval.model_validate({"by": "Zeina", "at": NOW.isoformat()})


def agent(code: str, name: str, line: str, confidence: float = 0.8) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=name),
        target_line_id=line,
        confidence=confidence,
        rationale="agent guess",
        source=MappingSource.AGENT,
        flags=(FIRST_SIGHT_FLAG,),
    )


@pytest.fixture
def session(sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy) -> ReviewSession:
    """The sample TB with agent proposals for every account but two: 999 is dormant? no:
    531 (cash on hand) has no proposal, and 701 is proposed wrongly."""
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    proposals = [
        agent(code, names[code], "sofp.cash_and_cash_equivalents" if code == "701" else line)
        for code, line in sample_truth.items()
        if code != "531"
    ]
    triaged = triage_all(sample_tb, proposals, ChartRules.load(ifrs))
    return ReviewSession(sample_tb, triaged, ifrs, reviewer="Zeina", client_id="sample_sal")


# --- Items ------------------------------------------------------------------------------------


def test_items_list_every_non_final_mapping_and_unproposed_account(session: ReviewSession) -> None:
    items = session.items()
    codes = [i.code for i in items]
    assert codes == [
        r.account_code for r in session.tb.rows
    ]  # everything is first sight or unproposed
    cash = next(i for i in items if i.code == "531")
    assert cash.decision is None
    assert cash.balance_side == "debit"
    assert cash.currencies == "USD"
    revenue = next(i for i in items if i.code == "701")
    assert revenue.decision is not None
    assert any(flag.startswith("RULE:") for flag in revenue.decision.flags)


def test_dormant_unproposed_account_is_not_an_item(ifrs: Taxonomy) -> None:
    rows = (
        TrialBalanceRow(
            account_code="512", account_name="Bank", debit=D(10), credit=D(0), currency="USD"
        ),
        TrialBalanceRow(
            account_code="101", account_name="Capital", debit=D(0), credit=D(10), currency="USD"
        ),
        TrialBalanceRow(
            account_code="999", account_name="Dormant", debit=D(0), credit=D(0), currency="USD"
        ),
    )
    tb = TrialBalance(
        entity="E", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), rows=rows
    )
    session = ReviewSession(tb, [], ifrs, "Zeina", "e")
    assert [i.code for i in session.items()] == ["512", "101"]


def test_leaf_lines_filter_by_id_or_title(session: ReviewSession) -> None:
    assert "sofp.inventories" in session.leaf_lines("invent")
    assert session.leaf_lines("Revenue") == ["pl.revenue"]
    assert "sofp.current_assets" not in session.leaf_lines("")  # a subtotal


# --- Decisions ---------------------------------------------------------------------------------


def test_approve_makes_the_proposal_final_and_records_the_reviewer(session: ReviewSession) -> None:
    session.apply("512", ReviewAction.APPROVE)
    bank = next(d for d in session.decisions if d.account.code == "512")
    assert bank.status is MappingStatus.APPROVED
    assert bank.source is MappingSource.AGENT
    assert bank.rationale.endswith("[approved by Zeina]")
    assert "512" not in [i.code for i in session.items()]


def test_correct_replaces_the_proposal_with_the_reviewers_decision(session: ReviewSession) -> None:
    session.apply("701", ReviewAction.CORRECT, "pl.revenue")
    revenue = next(d for d in session.decisions if d.account.code == "701")
    assert revenue.source is MappingSource.HUMAN
    assert revenue.status is MappingStatus.APPROVED
    assert revenue.target_line_id == "pl.revenue"
    assert revenue.confidence == 1.0
    assert revenue.rationale == "mapped by Zeina (was sofp.cash_and_cash_equivalents)"
    assert sum(d.account.code == "701" for d in session.decisions) == 1


def test_map_an_unproposed_account(session: ReviewSession) -> None:
    session.apply("531", ReviewAction.CORRECT, "sofp.cash_and_cash_equivalents")
    cash = next(d for d in session.decisions if d.account.code == "531")
    assert cash.rationale == "mapped by Zeina"
    assert cash.account.name == "Cash on hand"


def test_reject_blocks_release(session: ReviewSession) -> None:
    session.apply("512", ReviewAction.REJECT)
    bank = next(d for d in session.decisions if d.account.code == "512")
    assert bank.status is MappingStatus.REJECTED
    assert "512" in [i.code for i in session.items()]
    assert not session.release().ready_for_sign_off


def test_skip_changes_nothing(session: ReviewSession) -> None:
    before = list(session.decisions)
    session.apply("512", ReviewAction.SKIP)
    assert session.decisions == before


@pytest.mark.parametrize(
    ("code", "action", "line", "message"),
    [
        ("531", ReviewAction.APPROVE, None, "has no proposal to approve"),
        ("531", ReviewAction.REJECT, None, "has no proposal to reject"),
        ("512", ReviewAction.CORRECT, None, "needs a line id"),
        ("512", ReviewAction.CORRECT, "sofp.current_assets", "is not a leaf line"),
        ("512", ReviewAction.CORRECT, "pl.made_up", "is not a leaf line"),
        ("999", ReviewAction.CORRECT, "pl.revenue", "is not in the trial balance"),
    ],
)
def test_invalid_actions_are_refused(
    session: ReviewSession, code: str, action: ReviewAction, line: str | None, message: str
) -> None:
    with pytest.raises(ReviewError, match=message):
        session.apply(code, action, line)


def test_acknowledge_checks_the_line(session: ReviewSession) -> None:
    session.acknowledge("sofp.cash_and_cash_equivalents")
    assert session.acknowledged == {"sofp.cash_and_cash_equivalents"}
    with pytest.raises(ReviewError, match="is not a line"):
        session.acknowledge("nope")
    assert session.prior_year() is None


# --- Release and sign-off -------------------------------------------------------------------


def approve_all(session: ReviewSession, truth: dict[str, str]) -> None:
    for item in session.items():
        if item.decision is None or item.code == "701":
            session.apply(item.code, ReviewAction.CORRECT, truth[item.code])
        else:
            session.apply(item.code, ReviewAction.APPROVE)


def test_sign_off_needs_every_gate_to_pass(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    blocked = session.release()
    assert not blocked.ready_for_sign_off
    mappings = (
        save_final_mappings(
            final_decisions(session.decisions) or [], session.tb, "sample_sal", ifrs, APPROVAL
        )
        if final_decisions(session.decisions)
        else None
    )
    with pytest.raises(ReviewError, match="gates have not all passed"):
        session.sign_off(blocked, mappings, NOW)  # type: ignore[arg-type]


def test_sign_off_records_who_when_version_digest_and_gates(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    approve_all(session, sample_truth)
    released = session.release()
    assert released.ready_for_sign_off, released.report.failures
    assert released.statements is not None
    mappings = save_final_mappings(session.decisions, session.tb, "sample_sal", ifrs, APPROVAL)
    session.acknowledge("pl.revenue")
    signoff = session.sign_off(released, mappings, NOW)
    assert signoff.signed_by == "Zeina"
    assert signoff.signed_at == NOW
    assert signoff.mapping_version == mappings.version
    assert signoff.statements_sha256 == statements_digest(released.statements)
    assert signoff.period_end == session.tb.period_end
    assert signoff.acknowledged_lines == ("pl.revenue",)
    assert set(signoff.gates) == {r.gate for r in released.report.results}
    assert signoff.taxonomy_framework == ifrs.framework


def test_final_decisions_keeps_auto_passed_and_approved(session: ReviewSession) -> None:
    session.apply("512", ReviewAction.APPROVE)
    session.apply("701", ReviewAction.REJECT)
    finals = final_decisions(session.decisions)
    assert {d.status for d in finals} <= {MappingStatus.APPROVED, MappingStatus.AUTO_PASSED}
    assert "512" in {d.account.code for d in finals}
    assert "701" not in {d.account.code for d in finals}


# --- SignOff model -------------------------------------------------------------------------


def signoff_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "client_id": "sample_sal",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "signed_by": "Zeina",
        "signed_at": NOW.isoformat(),
        "mapping_version": "0123456789abcdef",
        "statements_sha256": "a" * 64,
        "taxonomy_framework": "ifrs_full",
        "taxonomy_version": "0.1.0-draft",
        "acknowledged_lines": ["pl.revenue"],
        "gates": ["tb_balanced"],
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "overrides",
    [
        {"period_end": date(2025, 12, 31)},  # unquoted date
        {"statements_sha256": "xyz"},
        {"mapping_version": "short"},
        {"gates": []},
        {"signed_at": "2026-03-01T10:00:00"},  # naive
        {"client_id": "../x"},
        {"extra": 1},
    ],
)
def test_malformed_sign_offs_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SignOff.model_validate(signoff_data(**overrides))


# --- ReleaseStore --------------------------------------------------------------------------


@pytest.fixture
def released(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> Any:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    signoff = SignOff.model_validate(signoff_data(statements_sha256=statements_digest(fs)))
    return fs, signoff


def test_store_round_trip_and_prior_year(released: Any, tmp_path: Path) -> None:
    fs, signoff = released
    store = ReleaseStore(tmp_path / "releases")
    statements_path, signoff_path = store.save(fs, signoff)
    assert statements_path.name == "2025-12-31.statements.json"
    assert signoff_path.name == "2025-12-31.signoff.yaml"
    assert "CONFIDENTIAL" in signoff_path.read_text(encoding="utf-8")
    back = store.load("sample_sal", date(2025, 12, 31))
    assert back.statements == fs
    assert back.signoff == signoff
    assert store.periods("sample_sal") == [date(2025, 12, 31)]
    assert store.latest_before("sample_sal", date(2026, 12, 31)) == back
    assert store.latest_before("sample_sal", date(2025, 12, 31)) is None
    assert store.latest_before("other", date(2026, 12, 31)) is None


def test_store_refuses_overwrite_and_mismatches(released: Any, tmp_path: Path) -> None:
    fs, signoff = released
    store = ReleaseStore(tmp_path / "releases")
    store.save(fs, signoff)
    with pytest.raises(ReleaseStoreError, match="never overwritten"):
        store.save(fs, signoff)
    wrong_digest = SignOff.model_validate(signoff_data(period_end="2026-12-31"))
    with pytest.raises(ReleaseStoreError, match="digest does not match"):
        store.save(fs, wrong_digest)
    wrong_period = SignOff.model_validate(
        signoff_data(period_end="2026-12-31", statements_sha256=statements_digest(fs))
    )
    with pytest.raises(ReleaseStoreError, match="period end does not match"):
        store.save(fs, wrong_period)
    with pytest.raises(ReleaseStoreError, match="invalid client id"):
        store.periods("../x")


def test_store_detects_edited_statements(released: Any, tmp_path: Path) -> None:
    fs, signoff = released
    store = ReleaseStore(tmp_path / "releases")
    statements_path, _ = store.save(fs, signoff)
    text = statements_path.read_text(encoding="utf-8").replace(
        '"profit": "44000.00"', '"profit": "44000.01"'
    )
    assert text != statements_path.read_text(encoding="utf-8")
    statements_path.write_text(text, encoding="utf-8")
    with pytest.raises(ReleaseStoreError, match="edited or damaged"):
        store.load("sample_sal", date(2025, 12, 31))


def test_store_reports_missing_and_malformed_files(released: Any, tmp_path: Path) -> None:
    fs, _ = released
    store = ReleaseStore(tmp_path / "releases")
    with pytest.raises(ReleaseStoreError, match="cannot read"):
        store.load("sample_sal", date(2025, 12, 31))
    statements_path, signoff_path = store.paths("sample_sal", date(2025, 12, 31))
    statements_path.parent.mkdir(parents=True)
    statements_path.write_text("{", encoding="utf-8")
    with pytest.raises(ReleaseStoreError, match="invalid statements file"):
        store.load("sample_sal", date(2025, 12, 31))
    statements_path.write_text(fs.model_dump_json(), encoding="utf-8")
    with pytest.raises(ReleaseStoreError, match="cannot read"):
        store.load("sample_sal", date(2025, 12, 31))
    signoff_path.write_text("signed_by: [", encoding="utf-8")
    with pytest.raises(ReleaseStoreError, match="invalid sign-off file"):
        store.load("sample_sal", date(2025, 12, 31))
    (statements_path.parent / "notes.txt").write_text("x", encoding="utf-8")
    assert store.periods("sample_sal") == [date(2025, 12, 31)]  # stray files are ignored here


def test_store_detects_a_file_at_the_wrong_path(released: Any, tmp_path: Path) -> None:
    fs, signoff = released
    store = ReleaseStore(tmp_path / "releases")
    store.save(fs, signoff)
    other = store.client_dir("other_sal")
    other.mkdir(parents=True)
    for path in store.client_dir("sample_sal").iterdir():
        (other / path.name).write_bytes(path.read_bytes())
    with pytest.raises(ReleaseStoreError, match="does not belong at this path"):
        store.load("other_sal", date(2025, 12, 31))


# --- Terminal -------------------------------------------------------------------------------


def run_screen(session: ReviewSession, answers: list[str]) -> tuple[TerminalReview, io.StringIO]:
    out = io.StringIO()
    screen = TerminalReview(session, read_from(answers), out)
    return screen, out


def test_terminal_walks_items_and_applies_commands(
    session: ReviewSession, sample_truth: dict[str, str]
) -> None:
    items = session.items()
    answers = []
    for item in items:
        if item.code == "531":
            answers += ["? cash", "m sofp.cash_and_cash_equivalents"]
        elif item.code == "701":
            answers += ["m", "m pl.revenue"]  # first attempt lacks the line id
        else:
            answers.append("a")
    screen, out = run_screen(session, answers)
    assert screen.review_mappings() is True
    text = out.getvalue()
    assert f"{len(items)} account(s) need your decision." in text
    assert "no proposal: this account must be mapped by hand" in text
    assert "sofp.cash_and_cash_equivalents: Cash and cash equivalents" in text  # the ? listing
    assert "cannot do that: m needs a line id" in text
    assert "flag: first sight" in text
    assert session.release().ready_for_sign_off


def test_terminal_help_unknown_and_quit(session: ReviewSession) -> None:
    screen, out = run_screen(session, ["", "zzz", "q"])
    assert screen.review_mappings() is False
    text = out.getvalue()
    assert text.count("approve the proposed line") == 2  # once up front, once on empty input
    assert "unknown command 'zzz'" in text


def test_terminal_end_of_input_counts_as_quit(session: ReviewSession) -> None:
    screen, _ = run_screen(session, [])
    assert screen.review_mappings() is False


def test_terminal_with_nothing_to_review(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    session = ReviewSession(sample_tb, sample_mappings, ifrs, "Zeina", "sample_sal")
    screen, out = run_screen(session, [])
    assert screen.review_mappings() is True
    assert "Nothing to review" in out.getvalue()


def test_terminal_acknowledges_moves_and_reports_gates(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    # Prior year: the same TB with every amount doubled makes every line move by 50%.
    rows = tuple(
        TrialBalanceRow(
            account_code=r.account_code,
            account_name=r.account_name,
            debit=r.debit * 2,
            credit=r.credit * 2,
            currency=r.currency,
        )
        for r in sample_tb.rows
    )
    prior_tb = TrialBalance(
        entity=sample_tb.entity,
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        rows=rows,
    )
    prior = PriorYear(build_statements(prior_tb, sample_mappings, ifrs))
    session = ReviewSession(sample_tb, sample_mappings, ifrs, "Zeina", "sample_sal", prior=prior)
    first = session.release()
    moves = next(r for r in first.report.failures if r.gate == "yoy_changes").details
    assert moves
    answers = ["y"] * (len(moves) - 1) + ["n"]
    screen, out = run_screen(session, answers)
    second = screen.acknowledge_moves(first)
    assert len(session.acknowledged) == len(moves) - 1
    assert not second.ready_for_sign_off  # one move left unacknowledged
    screen.report_gates(second)
    assert "FAIL  yoy_changes" in out.getvalue()
    session.acknowledge(moves[-1].split(":")[0])
    assert session.release().ready_for_sign_off
    assert screen.acknowledge_moves(session.release()) is not None


def test_confirm_sign_off_reads_yes_only(session: ReviewSession) -> None:
    screen, _ = run_screen(session, ["Y"])
    assert screen.confirm_sign_off() is True
    screen, _ = run_screen(session, ["no"])
    assert screen.confirm_sign_off() is False
    screen, _ = run_screen(session, [])
    assert screen.confirm_sign_off() is False


def test_store_failed_write_leaves_no_temp_file(
    released: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fs, signoff = released
    store = ReleaseStore(tmp_path / "releases")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("auditor_ai.review.store.os.replace", fail)
    with pytest.raises(OSError, match="disk full"):
        store.save(fs, signoff)
    assert list(store.client_dir("sample_sal").iterdir()) == []


def test_terminal_reject_command(session: ReviewSession) -> None:
    screen, _ = run_screen(session, ["r"])
    first = session.items()[0]
    assert screen._decide(first) is True
    rejected = next(d for d in session.decisions if d.account.code == first.code)
    assert rejected.status is MappingStatus.REJECTED


# --- Shared sign-off (increment 5) -----------------------------------------------------------


def stores(tmp_path: Path) -> tuple[MappingStore, ReleaseStore]:
    return MappingStore(tmp_path / "mappings"), ReleaseStore(tmp_path / "releases")


def test_finalize_writes_the_three_files_and_returns_their_paths(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    approve_all(session, sample_truth)
    released = session.release()
    store, releases = stores(tmp_path)
    result = finalize_sign_off(
        session, released, taxonomy=ifrs, store=store, releases=releases, now=NOW
    )
    assert isinstance(result, SignOffResult)
    for path in (result.mappings_path, result.statements_path, result.signoff_path):
        assert path.is_file(), path
    assert result.export_path is None
    saved = store.load_latest("sample_sal")
    assert saved is not None
    assert saved.version == result.mappings_version
    back = releases.load("sample_sal", date(2025, 12, 31))
    assert back.signoff.signed_by == "Zeina"
    assert back.signoff.signed_at == NOW
    assert back.signoff.mapping_version == result.mappings_version
    assert not list(tmp_path.glob("*.xlsx"))


def test_finalize_exports_only_when_asked(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    approve_all(session, sample_truth)
    store, releases = stores(tmp_path)
    export = tmp_path / "signed.xlsx"
    result = finalize_sign_off(
        session,
        session.release(),
        taxonomy=ifrs,
        store=store,
        releases=releases,
        now=NOW,
        export_path=export,
        notes=((3, "a note for the reviewer"),),
    )
    assert result.export_path == export
    assert load_workbook(export)["Cover"]["B6"].value.startswith("Signed off by Zeina on 2026")


def test_finalize_refuses_when_gates_failed_and_writes_nothing(
    session: ReviewSession, ifrs: Taxonomy, tmp_path: Path
) -> None:
    blocked = session.release()
    assert not blocked.ready_for_sign_off
    store, releases = stores(tmp_path)
    with pytest.raises(ReviewError, match="gates have not all passed"):
        finalize_sign_off(
            session,
            blocked,
            taxonomy=ifrs,
            store=store,
            releases=releases,
            now=NOW,
            export_path=tmp_path / "never.xlsx",
        )
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_a_failed_export_leaves_a_signed_release_that_can_be_exported_again(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """The export comes last and may fail (a missing folder here). The mappings and the release
    pair are already on disk, so the sign-off stands: the result says the export failed, and
    ``retry_export`` writes the workbook later without touching the three saved files."""
    approve_all(session, sample_truth)
    released = session.release()
    store, releases = stores(tmp_path)
    export = tmp_path / "missing" / "signed.xlsx"
    result = finalize_sign_off(
        session,
        released,
        taxonomy=ifrs,
        store=store,
        releases=releases,
        now=NOW,
        export_path=export,
        notes=((3, "a note"),),
    )
    assert result.export_path == export
    assert result.export_error is not None
    assert "signed.xlsx" in result.export_error  # the operator's own path, no account
    assert not export.exists()
    saved_files = [result.mappings_path, result.statements_path, result.signoff_path]
    assert all(p.is_file() for p in saved_files)
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in saved_files]
    assert releases.load("sample_sal", date(2025, 12, 31)).signoff == result.signoff
    export.parent.mkdir()
    again = retry_export(result, session, released, taxonomy=ifrs, notes=((3, "a note"),))
    assert again.export_error is None
    assert again.export_path == export
    assert load_workbook(export)["Cover"]["B6"].value.startswith("Signed off by Zeina on 2026")
    assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in saved_files] == before
    assert (again.mappings_version, again.signoff) == (result.mappings_version, result.signoff)


def test_retry_export_without_a_failure_or_without_a_path_changes_nothing(
    session: ReviewSession, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    approve_all(session, sample_truth)
    released = session.release()
    store, releases = stores(tmp_path)
    result = finalize_sign_off(
        session, released, taxonomy=ifrs, store=store, releases=releases, now=NOW
    )
    assert result.export_error is None
    assert retry_export(result, session, released, taxonomy=ifrs) == result
    assert not list(tmp_path.glob("*.xlsx"))
    failed = replace(result, export_error="disk full", export_path=tmp_path / "x.xlsx")
    with pytest.raises(ReviewError, match="no statements"):
        retry_export(failed, session, replace(released, statements=None), taxonomy=ifrs)
    assert not list(tmp_path.glob("*.xlsx"))


# --- Corrections with a note (increment 5) --------------------------------------------------


def test_correct_with_a_note_keeps_the_note_on_the_rationale(session: ReviewSession) -> None:
    session.correct("701", "pl.revenue", "sales returns are presented net under IFRS 15")
    decision = next(d for d in session.decisions if d.account.code == "701")
    assert decision.status is MappingStatus.APPROVED
    assert decision.source is MappingSource.HUMAN
    assert decision.target_line_id == "pl.revenue"
    assert decision.rationale == (
        "mapped by Zeina (was sofp.cash_and_cash_equivalents) — note: sales returns are "
        "presented net under IFRS 15"
    )


def test_correct_against_the_chart_rule_is_recorded_as_an_override(
    sample_tb: TrialBalance, ifrs: Taxonomy
) -> None:
    """Audit C item C4: a human may override the chart rule, but never silently."""
    rules = ChartRules.load(ifrs)
    session = ReviewSession(sample_tb, [], ifrs, "Zeina", "sample_sal", rules=rules)
    note = "the client books sales here"
    warnings = session.correct("701", "sofp.cash_and_cash_equivalents", note)
    (violation,) = rules.violations("701", "sofp.cash_and_cash_equivalents")
    assert warnings == [violation]
    assert violation.startswith("class 7 account cannot map to 'sofp.cash_and_cash_equivalents'")
    decision = next(d for d in session.decisions if d.account.code == "701")
    assert decision.status is MappingStatus.APPROVED
    assert decision.rationale == f"mapped by Zeina — override: {violation} — note: {note}"
    assert session.correct("531", "sofp.cash_and_cash_equivalents", "petty cash") == []
    legal = next(d for d in session.decisions if d.account.code == "531")
    assert "override" not in legal.rationale


def test_terminal_names_the_rule_violation_on_a_correction(
    sample_tb: TrialBalance, ifrs: Taxonomy
) -> None:
    rules = ChartRules.load(ifrs)
    session = ReviewSession(sample_tb, [], ifrs, "Zeina", "sample_sal", rules=rules)
    to_cash = "m sofp.cash_and_cash_equivalents"
    answers = [to_cash if item.code == "701" else "s" for item in session.items()]
    screen, out = run_screen(session, answers)
    assert screen.review_mappings() is True
    text = out.getvalue()
    assert "warning: class 7 account cannot map to 'sofp.cash_and_cash_equivalents'" in text
    assert "recorded as an override" in text
    decision = next(d for d in session.decisions if d.account.code == "701")
    assert "override: class 7 account cannot map" in decision.rationale


def test_correct_truncates_the_note_never_the_prefix(session: ReviewSession) -> None:
    session.correct("531", "sofp.cash_and_cash_equivalents", "x" * 2000)
    decision = next(d for d in session.decisions if d.account.code == "531")
    assert len(decision.rationale) == 1000
    assert decision.rationale.startswith("mapped by Zeina — note: xxx")


@pytest.mark.parametrize(
    ("line_id", "note", "message"),
    [
        ("pl.revenue", "   ", "needs a note"),
        ("sofp.assets", "fine", "not a leaf line"),
        ("pl.revenue", "badnote", "invalid note"),
    ],
)
def test_bad_corrections_change_nothing(
    session: ReviewSession, line_id: str, note: str, message: str
) -> None:
    before = list(session.decisions)
    with pytest.raises(ReviewError, match=message):
        session.correct("701", line_id, note)
    assert session.decisions == before
