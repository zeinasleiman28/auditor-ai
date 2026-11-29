"""Group approval (increment 6, UI rule 4): a statement line's waiting accounts are approved
in one request, as a distinct audit event; an account that is Unsure, breaks a rule, has no
suggestion or whose balance changed side is pinned to an individual decision and refused
from any group or bulk approval, server side."""

import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st
from test_web_app import agent, make_session, make_state

from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import IngestOptions, load_trial_balance
from auditor_ai.mapping import ChartRules
from auditor_ai.review import ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import Taxonomy, load_framework
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.queue import build_queue

ADMIN = "pl.administrative_expense"  # 622 and 641 in the sample: a clean group of two


@pytest.fixture
def client(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> TestClient:
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def rows_by_code(client: TestClient) -> dict[str, Any]:
    return {r["code"]: r for r in client.get("/api/queue").json()["rows"]}


def test_rows_say_whether_they_are_pinned_and_carry_the_line_order(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    rules = ChartRules.load(ifrs)
    session = make_session(sample_tb, sample_truth, ifrs)
    rows = {r.code: r for r in build_queue(session, rules)}
    assert rows["701"].pinned  # breaks a rule
    assert rows["531"].pinned  # no suggestion
    assert not rows["411"].pinned  # fairly sure, new account, large balance: a group decision
    assert not rows["758"].pinned
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    unsure = agent("622", names["622"], ADMIN, 0.4, True)
    low = ReviewSession(sample_tb, triage_all(sample_tb, [unsure], rules), ifrs, "Zeina", "s")
    assert {r.code: r for r in build_queue(low, rules)}["622"].pinned  # Unsure
    order = list(ifrs.lines_by_id())
    assert rows["622"].line_order == order.index(ADMIN)
    assert rows["531"].line_order is None
    assert rows["622"].line_order is not None
    assert rows["758"].line_order is not None
    assert rows["758"].line_order == order.index("pl.other_income")


def test_a_clean_group_is_approved_and_each_event_is_a_group_approval(client: TestClient) -> None:
    before = rows_by_code(client)
    assert {before["622"]["status"], before["641"]["status"]} == {"needs_review"}
    reply = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["622", "641"]})
    assert reply.status_code == 200, reply.text
    assert reply.json()["applied"] == 2
    after = rows_by_code(client)
    assert after["622"]["status"] == after["641"]["status"] == "approved"
    events = client.get("/api/events").json()
    assert [(e["action"], e["code"], e["label"]) for e in events] == [
        ("group-approve", "622", "Approved with its group"),
        ("group-approve", "641", "Approved with its group"),
    ]
    assert reply.json()["counts"]["approved"] == 2
    # One by one is still "approve", a different event.
    assert client.post("/api/accounts/411/decision", json={"action": "approve"}).status_code == 200
    assert client.get("/api/events").json()[-1]["action"] == "approve"


def test_a_group_with_a_pinned_row_is_refused_as_a_whole(client: TestClient) -> None:
    before = rows_by_code(client)
    reply = client.post(
        "/api/lines/sofp.cash_and_cash_equivalents/approve", json={"codes": ["512", "701"]}
    )
    assert reply.status_code == 400
    assert reply.json()["detail"].startswith("needs an individual decision")
    assert "701" in reply.json()["message"]
    assert "one by one" in reply.json()["message"]
    assert rows_by_code(client) == before  # nothing changed, not even 512
    assert client.get("/api/events").json() == []


def test_an_unsure_row_is_refused_from_its_group(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    proposals = [
        agent("622", names["622"], ADMIN, 0.4, True),
        agent("641", names["641"], ADMIN, 0.8, True),
    ]
    rules = ChartRules.load(ifrs)
    session = ReviewSession(
        sample_tb, triage_all(sample_tb, proposals, rules), ifrs, "Zeina", "s", rules=rules
    )
    state = make_state(session, ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    reply = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["622", "641"]})
    assert reply.status_code == 400
    assert "622" in reply.json()["message"]
    assert rows_by_code(client)["641"]["status"] == "needs_review"
    alone = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["641"]})
    assert alone.status_code == 200


def test_a_code_from_another_line_or_already_decided_or_unknown_is_refused(
    client: TestClient,
) -> None:
    elsewhere = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["622", "411"]})
    assert elsewhere.status_code == 400
    assert elsewhere.json()["detail"].startswith("not on this line")
    assert "411" in elsewhere.json()["message"]
    unknown = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["622", "999"]})
    assert unknown.status_code == 400
    assert "999" in unknown.json()["message"]
    empty = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": []})
    assert empty.status_code == 400
    assert client.post("/api/accounts/622/decision", json={"action": "approve"}).status_code == 200
    decided = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["622", "641"]})
    assert decided.status_code == 400
    assert decided.json()["detail"].startswith("already decided")
    assert rows_by_code(client)["641"]["status"] == "needs_review"
    extra = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": ["641"], "note": "x"})
    assert extra.status_code == 422


def test_bulk_approval_refuses_a_pinned_row_but_bulk_rejection_does_not(
    client: TestClient,
) -> None:
    before = rows_by_code(client)
    reply = client.post("/api/decisions/bulk", json={"codes": ["622", "701"], "action": "approve"})
    assert reply.status_code == 400
    assert "701" in reply.json()["message"]
    assert "one by one" in reply.json()["message"]
    assert rows_by_code(client) == before
    rejected = client.post("/api/decisions/bulk", json={"codes": ["701"], "action": "reject"})
    assert rejected.status_code == 200


def test_the_gates_agree_for_group_and_individual_approval(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    def finished(by_group: bool) -> list[tuple[str, bool]]:
        state = make_state(
            make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path / str(by_group)
        )
        client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
        rows = rows_by_code(client)
        waiting = [r for r in rows.values() if r["status"] == "needs_review" and not r["pinned"]]
        if by_group:
            groups: dict[str, list[str]] = {}
            for r in waiting:
                groups.setdefault(r["line_id"], []).append(r["code"])
            for line_id, codes in groups.items():
                reply = client.post(f"/api/lines/{line_id}/approve", json={"codes": codes})
                assert reply.status_code == 200, reply.text
        else:
            for r in waiting:
                reply = client.post(
                    f"/api/accounts/{r['code']}/decision", json={"action": "approve"}
                )
                assert reply.status_code == 200, reply.text
        for code, line in (("701", "pl.revenue"), ("531", "sofp.cash_and_cash_equivalents")):
            client.post(
                f"/api/accounts/{code}/decision",
                json={"action": "correct", "line_id": line, "note": "one by one"},
            )
        release = client.get("/api/release").json()
        assert release["ready"] is True
        return [(g["gate"], g["passed"]) for g in release["gates"]]

    assert finished(by_group=True) == finished(by_group=False)


IFRS = load_framework("ifrs_full")  # module level for the Hypothesis test
FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
TRUTH = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}").mappings


def fresh_client() -> TestClient:
    """A client over the sample session, built without fixtures (Hypothesis examples)."""
    tb = load_trial_balance(
        FIXTURES / "tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    ).trial_balance
    state = make_state(make_session(tb, dict(TRUTH), IFRS), IFRS, Path(tempfile.mkdtemp()))
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


@given(st.sets(st.sampled_from(["622", "641"])))
def test_group_approval_never_changes_a_row_outside_the_request(subset: set[str]) -> None:
    client = fresh_client()
    before = rows_by_code(client)
    reply = client.post(f"/api/lines/{ADMIN}/approve", json={"codes": sorted(subset)})
    after = rows_by_code(client)
    if not subset:
        assert reply.status_code == 400
        assert after == before
        return
    assert reply.status_code == 200, reply.text
    for code, row in after.items():
        if code in subset:
            assert row["status"] == "approved"
            assert row["line_id"] == TRUTH[code]
        else:
            assert row == before[code], code
