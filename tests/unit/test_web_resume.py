"""The review is saved after every accepted change and can be continued (increment 7, step 3).

Synthetic data only. The private folder is a scratch folder (``tmp_path`` or a temporary one)."""

import os
import secrets
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st
from test_web_app import approve_everything, make_session, make_state
from test_web_upload import FakePipeline, upload, wait_for

from auditor_ai.domain import MappingDecision, TrialBalance, TrialBalanceRow
from auditor_ai.ingest import IngestOptions, load_trial_balance
from auditor_ai.mapping import ChartRules
from auditor_ai.review import ReviewSession
from auditor_ai.review.progress import FILE_NAME, ProgressStore, apply_event
from auditor_ai.statements import PriorYear, build_statements
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import Taxonomy, load_framework
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.events import EventLog
from auditor_ai.web.state import Workspace

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"
ADMIN = "pl.administrative_expense"


def prior_year(tb: TrialBalance, mappings: list[MappingDecision], ifrs: Taxonomy) -> PriorYear:
    """Last year with every balance doubled, so every line moved and needs acknowledging."""
    doubled = TrialBalance(
        entity=tb.entity,
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        rows=tuple(
            TrialBalanceRow(
                account_code=r.account_code,
                account_name=r.account_name,
                debit=r.debit * 2,
                credit=r.credit * 2,
                currency=r.currency,
            )
            for r in tb.rows
        ),
    )
    return PriorYear(build_statements(doubled, mappings, ifrs))


@pytest.fixture
def store(tmp_path: Path) -> ProgressStore:
    return ProgressStore(tmp_path / "private" / FILE_NAME)


@pytest.fixture
def session(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> ReviewSession:
    return make_session(sample_tb, sample_truth, ifrs, prior_year(sample_tb, sample_mappings, ifrs))


@pytest.fixture
def state(session: ReviewSession, ifrs: Taxonomy, tmp_path: Path, store: ProgressStore) -> AppState:
    made = make_state(session, ifrs, tmp_path)
    made.saves_to = store
    return made


@pytest.fixture
def client(state: AppState) -> TestClient:
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def recorded(client: TestClient) -> list[str]:
    return [e["action"] for e in client.get("/api/events").json()]


# --- saving ------------------------------------------------------------------------------------


def test_the_suggestions_as_the_review_opened_are_kept_on_the_state(state: AppState) -> None:
    assert state.proposals == tuple(state.session.decisions)
    assert len(state.proposals) == 18


def test_every_accepted_change_is_on_disk_before_the_reply(
    client: TestClient, store: ProgressStore, state: AppState
) -> None:
    assert not store.exists()  # nothing was decided yet
    steps: list[tuple[str, dict[str, Any]]] = [
        ("/api/accounts/411/decision", {"action": "approve"}),
        ("/api/accounts/401/decision", {"action": "reject"}),
        ("/api/accounts/625/decision", {"action": "skip"}),
        ("/api/accounts/701/decision", {"action": "correct", "line_id": "pl.revenue", "note": "x"}),
        ("/api/decisions/bulk", {"codes": ["101", "120"], "action": "approve"}),
        (f"/api/lines/{ADMIN}/approve", {"codes": ["622", "641"]}),
    ]
    for path, body in steps:
        assert client.post(path, json=body).status_code == 200, path
        saved = store.load()
        assert [e.action for e in saved.events] == recorded(client), path
    assert recorded(client) == [
        "approve",
        "reject",
        "skip",
        "correct",
        "approve",
        "approve",
        "group-approve",
        "group-approve",
    ]
    saved = store.load()
    assert saved.proposals == state.proposals  # the opening suggestions, not the decisions
    assert saved.tb == state.session.tb
    assert (saved.client_id, saved.reviewer, saved.file_name) == (
        "sample_sal",
        "Zeina",
        "tb_small_usd.csv",
    )
    assert saved.abstained == {"531": "the name alone does not say which asset"}
    assert saved.notes == ((23, "totals row skipped"),)
    assert saved.events[3].note == "x"
    assert (saved.events[3].old_line_id, saved.events[3].new_line_id) == (
        "sofp.cash_and_cash_equivalents",
        "pl.revenue",
    )


def test_an_acknowledged_change_is_saved_too(client: TestClient, store: ProgressStore) -> None:
    approve_everything(client)
    moves = client.get("/api/release").json()["moves"]
    assert moves
    first = moves[0]["line_id"]
    assert client.post("/api/release/acknowledge", json={"line_id": first}).status_code == 200
    last = store.load().events[-1]
    assert (last.action, last.code, last.new_line_id) == ("acknowledge", "", first)


def test_a_refused_change_writes_nothing(client: TestClient, store: ProgressStore) -> None:
    refusals: list[tuple[str, dict[str, Any]]] = [
        ("/api/accounts/531/decision", {"action": "approve"}),  # nothing to approve
        ("/api/accounts/701/decision", {"action": "correct", "line_id": "", "note": "n"}),
        ("/api/decisions/bulk", {"codes": ["999"], "action": "approve"}),
        (f"/api/lines/{ADMIN}/approve", {"codes": ["701"]}),
        ("/api/release/acknowledge", {"line_id": "sofp.nope"}),
    ]
    for path, body in refusals:
        assert client.post(path, json=body).status_code >= 400, path
    assert not store.exists()
    assert recorded(client) == []


def test_a_review_started_with_the_file_on_the_command_line_is_not_saved(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    plain = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    assert plain.saves_to is None
    bare = TestClient(create_app(plain), headers={TOKEN_HEADER: plain.token})
    assert bare.post("/api/accounts/411/decision", json={"action": "approve"}).status_code == 200
    assert bare.get("/api/engagement").json()["saved_as_you_go"] is False
    assert list(tmp_path.rglob("*.json")) == []


def test_the_page_is_told_the_review_is_saved_as_it_goes(client: TestClient) -> None:
    assert client.get("/api/engagement").json()["saved_as_you_go"] is True


def test_a_save_that_fails_is_said_in_plain_words_and_the_previous_file_stays(
    client: TestClient,
    store: ProgressStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert client.post("/api/accounts/411/decision", json={"action": "approve"}).status_code == 200
    before = store.path.read_bytes()

    def disk_full(src: object, dst: object) -> None:
        raise OSError("No space left: SENTINELPATH")

    monkeypatch.setattr(os, "replace", disk_full)
    reply = client.post("/api/accounts/401/decision", json={"action": "approve"})
    monkeypatch.undo()
    assert reply.status_code == 500
    body = reply.json()
    assert body["detail"] == "the review could not be saved"
    assert "could not be saved on this computer" in body["message"]
    assert "SENTINELPATH" not in reply.text
    assert store.path.read_bytes() == before  # the file of the last good save, whole
    logged = capsys.readouterr().err
    assert "save_failed: OSError" in logged
    assert "SENTINELPATH" not in logged
    # The next change that saves writes everything, the unsaved decision included.
    assert client.post("/api/accounts/101/decision", json={"action": "approve"}).status_code == 200
    assert [e.code for e in store.load().events] == ["411", "401", "101"]


def test_the_saved_file_is_gone_after_sign_off(client: TestClient, store: ProgressStore) -> None:
    approve_everything(client)
    for move in client.get("/api/release").json()["moves"]:
        client.post("/api/release/acknowledge", json={"line_id": move["line_id"]})
    assert store.exists()
    refused = client.post("/api/sign-off", json={"reviewer": "Someone", "confirm": True})
    assert refused.status_code == 403
    assert store.exists()  # a refused sign-off keeps the saved work
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    assert not store.exists()
    assert list(store.path.parent.glob("*.json")) == []


IFRS = load_framework("ifrs_full")  # module level for the Hypothesis test (no fixtures there)
RULES = ChartRules.load(IFRS)
TRUTH = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}").mappings
CODES = sorted(TRUTH)
LINES = sorted(set(TRUTH.values()))
ONE_ACTION = st.one_of(
    st.tuples(st.sampled_from(["approve", "reject", "skip"]), st.sampled_from(CODES)),
    st.tuples(st.just("correct"), st.sampled_from(CODES), st.sampled_from(LINES)),
    st.tuples(st.just("group"), st.sampled_from(LINES)),
    st.tuples(st.just("bulk"), st.lists(st.sampled_from(CODES), max_size=3)),
    st.tuples(st.just("acknowledge"), st.sampled_from(LINES)),
)


def sample_from_the_file() -> TrialBalance:
    return load_trial_balance(
        SMALL,
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    ).trial_balance


OPENED = make_session(sample_from_the_file(), dict(TRUTH), IFRS)
TEMPLATE = make_state(OPENED, IFRS, Path("never-written"))


def fresh_state(folder: Path) -> AppState:
    """The sample review as it opens, from parts built once (Hypothesis runs this often)."""
    session = replace(OPENED, decisions=list(OPENED.decisions), acknowledged=set())
    return replace(
        TEMPLATE,
        session=session,
        events=EventLog(),
        move_details={},
        lock=threading.Lock(),
        saves_to=ProgressStore(folder / FILE_NAME),
    )


def send(client: TestClient, action: tuple[Any, ...]) -> None:
    """One action of the accountant; a refused one changes nothing and is not recorded."""
    kind = action[0]
    if kind == "correct":
        body = {"action": "correct", "line_id": action[2], "note": "checked"}
        client.post(f"/api/accounts/{action[1]}/decision", json=body)
    elif kind == "group":
        rows = client.get("/api/queue").json()["rows"]
        codes = [r["code"] for r in rows if r["line_id"] == action[1] and not r["pinned"]]
        client.post(f"/api/lines/{action[1]}/approve", json={"codes": codes})
    elif kind == "bulk":
        client.post("/api/decisions/bulk", json={"codes": action[1], "action": "approve"})
    elif kind == "acknowledge":
        client.post("/api/release/acknowledge", json={"line_id": action[1]})
    else:
        client.post(f"/api/accounts/{action[1]}/decision", json={"action": kind})


@pytest.fixture(scope="module")
def one_app() -> Iterator[tuple[Workspace, TestClient]]:
    """One application for every Hypothesis example (building it is the slow part); each
    example puts a fresh review into the workspace."""
    workspace = Workspace.ready(TEMPLATE)
    with TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token}) as client:
        yield workspace, client


@given(st.lists(ONE_ACTION, max_size=6))
def test_save_then_load_gives_the_session_back_whatever_was_decided(
    one_app: tuple[Workspace, TestClient], actions: list[tuple[Any, ...]]
) -> None:
    """The saved file plus the replay is the live session: same decisions in the same order,
    same acknowledged changes, same trial balance, same audit trail."""
    workspace, client = one_app
    # The flush to the disk is skipped here only: this test is about what the file holds, and
    # it runs hundreds of times in CI. The atomic write has its own tests.
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(os, "fsync"):
        live = workspace.state = fresh_state(Path(folder))
        assert live.saves_to is not None
        for action in actions:
            send(client, action)
        if not live.saves_to.exists():
            assert not live.events.all()  # nothing was recorded, so nothing had to be on disk
            return
        saved = live.saves_to.load()
    again = ReviewSession(
        saved.tb,
        list(saved.proposals),
        IFRS,
        reviewer=saved.reviewer,
        client_id=saved.client_id,
        abstained=dict(saved.abstained),
        rules=RULES,
    )
    for recorded_event in saved.events:
        apply_event(again, recorded_event)
    assert again.decisions == live.session.decisions
    assert again.acknowledged == live.session.acknowledged
    assert again.abstained == live.session.abstained
    assert again.tb == live.session.tb
    assert [(e.action, e.code, e.at) for e in saved.events] == [
        (e.action, e.code, e.at) for e in live.events.all()
    ]


def test_an_uploaded_review_is_saved_before_the_first_decision(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    ifrs: Taxonomy,
    tmp_path: Path,
    store: ProgressStore,
) -> None:
    """The suggestions took the AI minutes to make: they are on disk as soon as they exist."""
    canned = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    workspace = Workspace(
        token=secrets.token_urlsafe(32), pipeline=FakePipeline(canned), saves_to=store
    )
    uploader = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    assert upload(uploader, SMALL.read_bytes()).status_code == 200
    wait_for(uploader, "ready")
    saved = store.load()
    assert saved.events == ()
    assert saved.proposals == canned.proposals
    assert canned.saves_to is store
