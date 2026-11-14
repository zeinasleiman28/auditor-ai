"""The saved review (increment 7, step 3): one file, written atomically, loaded strictly.

Synthetic data only. The private folder is a scratch folder (``tmp_path``)."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import Settings
from auditor_ai.domain import MappingDecision, MappingStatus, TrialBalance
from auditor_ai.mapping import ChartRules
from auditor_ai.review import ReviewAction, ReviewSession
from auditor_ai.review.progress import (
    FILE_NAME,
    ProgressStore,
    SavedEvent,
    SavedReview,
    SavedReviewError,
    apply_event,
    tb_digest,
)
from auditor_ai.statements import triage_all
from auditor_ai.taxonomy import Taxonomy

AT = datetime(2026, 11, 14, 9, 30, tzinfo=UTC)
REPO = Path(__file__).parents[2]


def proposals(
    tb: TrialBalance, truth: dict[str, str], ifrs: Taxonomy
) -> tuple[MappingDecision, ...]:
    """Every account suggested to its true line at 0.8, triaged: all wait for the accountant."""
    from test_web_app import agent  # noqa: PLC0415 (the shared proposal builder)

    names = {r.account_code: r.account_name for r in tb.rows}
    made = [agent(code, names[code], line, 0.8, first_sight=True) for code, line in truth.items()]
    return tuple(triage_all(tb, made, ChartRules.load(ifrs)))


def event(action: str, code: str = "", new: str | None = None, note: str | None = None) -> Any:
    return SavedEvent(
        at=AT, who="Zeina", action=action, code=code, old_line_id=None, new_line_id=new, note=note
    )


@pytest.fixture
def saved(sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy) -> SavedReview:
    return SavedReview(
        format_version=1,
        tb_sha256=tb_digest(sample_tb),
        client_id="sample_sal",
        reviewer="Zeina",
        file_name="tb_small_usd.csv",
        tb=sample_tb,
        proposals=proposals(sample_tb, sample_truth, ifrs),
        abstained={"531": "the name alone does not say which asset"},
        notes=((23, "totals row skipped"), (None, "header found on row 1")),
        events=(event("approve", "411"), event("correct", "701", "pl.revenue", "sales")),
        propose_summary="No saved mappings for client 'sample_sal'.",
        agent_ran=True,
        saved_found=False,
        uploaded_at=AT,
        classify_seconds=135,
        model="qwen2.5:7b-instruct",
    )


@pytest.fixture
def store(tmp_path: Path) -> ProgressStore:
    return ProgressStore(tmp_path / "private" / FILE_NAME)


def test_the_file_lives_in_the_private_folder_which_git_ignores(tmp_path: Path) -> None:
    found = ProgressStore.from_settings(Settings(_env_file=None, private_data_dir=tmp_path))
    assert found.path == tmp_path / "review-in-progress.json"
    default = ProgressStore.from_settings(Settings(_env_file=None)).path
    ignored = subprocess.run(  # noqa: S603 (fixed arguments)
        ["git", "check-ignore", "-q", str(default)],  # noqa: S607 (git from the PATH)
        cwd=REPO,
        check=False,
    )
    assert ignored.returncode == 0  # never committed


def test_save_then_load_gives_the_same_review(store: ProgressStore, saved: SavedReview) -> None:
    assert not store.exists()
    store.save(saved)
    assert store.exists()
    assert store.load() == saved
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data["format_version"] == 1
    assert data["tb_sha256"] == tb_digest(saved.tb)
    assert data["tb"]["rows"][0]["debit"] == "0"  # amounts are text, never a JSON number
    assert "decisions" not in data  # the current decisions are replayed, never stored
    assert list(store.path.parent.iterdir()) == [store.path]  # no temporary file left


def test_a_crash_between_the_temporary_write_and_the_replace_leaves_the_previous_file(
    store: ProgressStore, saved: SavedReview, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save(saved)
    before = store.path.read_bytes()

    def power_cut(src: object, dst: object) -> None:
        raise OSError("the disk went away")

    monkeypatch.setattr(os, "replace", power_cut)
    later = saved.model_copy(update={"events": (*saved.events, event("approve", "401"))})
    with pytest.raises(OSError, match="the disk went away"):
        store.save(later)
    monkeypatch.undo()
    assert store.path.read_bytes() == before  # the old file, whole
    assert store.load() == saved
    assert list(store.path.parent.iterdir()) == [store.path]  # the half-written copy is gone


def rewrite(store: ProgressStore, change: Any) -> None:
    data = json.loads(store.path.read_text(encoding="utf-8"))
    change(data)
    store.path.write_text(json.dumps(data), encoding="utf-8")


def tampered_status(data: dict[str, Any]) -> None:
    data["proposals"][0]["status"] = "approved"  # nobody approved it: no event says so


def auto_passed_with_a_reason(data: dict[str, Any]) -> None:
    data["proposals"][0]["status"] = "auto_passed"  # it still carries a reason to check


def rejected_from_the_start(data: dict[str, Any]) -> None:
    data["proposals"][0]["status"] = "rejected"


def wrong_hash(data: dict[str, Any]) -> None:
    data["tb_sha256"] = "0" * 64


def edited_amount(data: dict[str, Any]) -> None:
    first, second = data["tb"]["rows"][0], data["tb"]["rows"][1]  # both credits: still balanced
    first["credit"], second["credit"] = "50001.00", "9999.00"


def unknown_version(data: dict[str, Any]) -> None:
    data["format_version"] = 2


def float_amount(data: dict[str, Any]) -> None:
    data["tb"]["rows"][0]["credit"] = 50000.0


def extra_field(data: dict[str, Any]) -> None:
    data["decisions"] = []


@pytest.mark.parametrize(
    "change",
    [
        tampered_status,
        auto_passed_with_a_reason,
        rejected_from_the_start,
        wrong_hash,
        edited_amount,
        unknown_version,
        float_amount,
        extra_field,
    ],
)
def test_a_file_that_does_not_hold_together_is_refused(
    store: ProgressStore, saved: SavedReview, change: Any
) -> None:
    store.save(saved)
    rewrite(store, change)
    with pytest.raises(SavedReviewError) as refused:
        store.load()
    assert str(refused.value) == "the saved review cannot be read"  # a constant: no value echoed


@pytest.mark.parametrize(
    "content", [b"", b'{"format_version": 1, "tb_sha2', b"\xff\xfe\x00not text"]
)
def test_truncated_or_unreadable_content_is_refused(store: ProgressStore, content: bytes) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(content)
    with pytest.raises(SavedReviewError):
        store.load()


def test_a_missing_file_is_refused_too(store: ProgressStore) -> None:
    with pytest.raises(SavedReviewError):
        store.load()


def test_a_hand_made_approval_may_arrive_approved(
    store: ProgressStore, saved: SavedReview, make_approved: Any
) -> None:
    """Mappings the reviewer gave by hand are their own decisions: approved, source human."""
    (hand,) = make_approved({"411": "sofp.trade_and_other_current_receivables"}, {"411": "Cust"})
    kept = tuple(d for d in saved.proposals if d.account.code != "411")
    store.save(saved.model_copy(update={"proposals": (*kept, hand), "events": ()}))
    assert store.load().proposals[-1].status is MappingStatus.APPROVED


def test_discard_removes_the_file_and_set_aside_keeps_it_under_another_name(
    store: ProgressStore, saved: SavedReview
) -> None:
    store.discard()  # nothing to remove is not an error
    store.save(saved)
    kept = store.set_aside(AT)
    assert not store.exists()
    assert kept.parent == store.path.parent  # still in the private folder
    assert kept.name == "review-in-progress.unreadable-20261114T093000.json"
    assert json.loads(kept.read_text(encoding="utf-8"))["client_id"] == "sample_sal"
    store.save(saved)
    store.discard()
    assert not store.exists()
    assert kept.is_file()


def session_for(saved: SavedReview, ifrs: Taxonomy) -> ReviewSession:
    return ReviewSession(
        saved.tb,
        list(saved.proposals),
        ifrs,
        reviewer=saved.reviewer,
        client_id=saved.client_id,
        rules=ChartRules.load(ifrs),
    )


def test_recorded_actions_are_re_applied_through_the_session(
    saved: SavedReview, ifrs: Taxonomy
) -> None:
    live = session_for(saved, ifrs)
    live.apply("411", ReviewAction.APPROVE)
    live.apply("401", ReviewAction.APPROVE)
    live.apply("622", ReviewAction.REJECT)
    live.correct("701", "pl.other_income", "not sales")
    live.acknowledge("pl.revenue")
    replayed = session_for(saved, ifrs)
    for recorded in (
        event("approve", "411"),
        event("group-approve", "401"),
        event("reject", "622"),
        event("skip", "625"),
        event("correct", "701", "pl.other_income", "not sales"),
        event("acknowledge", "", "pl.revenue"),
        event("resume"),
    ):
        apply_event(replayed, recorded)
    assert replayed.decisions == live.decisions
    assert replayed.acknowledged == live.acknowledged == {"pl.revenue"}


@pytest.mark.parametrize(
    "recorded",
    [
        event("sign-off"),  # a signed review has no saved file: this action is never in one
        event("made-up", "411"),
        event("approve", "999"),  # an account with nothing to approve
        event("correct", "701", "sofp.assets", "a total, not a line"),
        event("correct", "701", None, "no line"),
        event("correct", "701", "pl.revenue", None),
        event("acknowledge", "", "sofp.nope"),
        event("acknowledge"),
    ],
)
def test_an_action_that_cannot_be_applied_refuses_the_file(
    saved: SavedReview, ifrs: Taxonomy, recorded: SavedEvent
) -> None:
    with pytest.raises(SavedReviewError):
        apply_event(session_for(saved, ifrs), recorded)
