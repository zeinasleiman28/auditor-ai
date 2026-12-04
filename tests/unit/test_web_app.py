"""Unit tests for the web app: token and origin on every route, headers, decisions, release,
sign-off, and the rule that no amount is ever a JSON number."""

import json
import re
import secrets
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from auditor_ai.config import get_settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.ingest import IngestNote
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules, ClientMappings, MappingStore
from auditor_ai.mapping.llm import LLMReply, LLMUsage
from auditor_ai.observability import BatchMetrics, RunMetrics
from auditor_ai.review import ReleaseStore, ReviewSession, statements_digest
from auditor_ai.review.assistant import reply_schema
from auditor_ai.statements import PriorYear, build_statements, triage_all, try_release
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import app as app_module
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.events import EventLog

DEMO = Path(__file__).parents[2] / "docs" / "demo.md"
OWN = "http://testserver"
EVIL = "http://evil.example"


def agent(code: str, name: str, line: str, confidence: float, first_sight: bool) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=name),
        target_line_id=line,
        confidence=confidence,
        rationale="agent guess",
        source=MappingSource.AGENT,
        flags=(FIRST_SIGHT_FLAG,) if first_sight else (),
    )


def make_session(
    tb: TrialBalance, truth: dict[str, str], ifrs: Taxonomy, prior: PriorYear | None = None
) -> ReviewSession:
    """531 unproposed; 758 auto-passes (0.95, no flag, immaterial); 701 proposed to a wrong line;
    the rest need review on first sight."""
    names = {r.account_code: r.account_name for r in tb.rows}
    proposals = [
        agent(
            code,
            names[code],
            "sofp.cash_and_cash_equivalents" if code == "701" else line,
            0.95 if code == "758" else 0.8,
            first_sight=code != "758",
        )
        for code, line in truth.items()
        if code != "531"
    ]
    triaged = triage_all(tb, proposals, ChartRules.load(ifrs))
    return ReviewSession(
        tb,
        triaged,
        ifrs,
        reviewer="Zeina",
        client_id="sample_sal",
        prior=prior,
        abstained={"531": "the name alone does not say which asset"},
        rules=ChartRules.load(ifrs),
    )


RECORD = BatchMetrics(
    trace_id="t" * 32,
    span_id="s" * 32,
    batch_index=0,
    accounts=19,
    proposed=18,
    abstained=1,
    latency_s=0.25,
    tokens_in=700,
    tokens_out=120,
    outcome="ok",
    retries=0,
    backend="local",
    model="qwen2.5:7b-instruct",
    prompt_version="3",
)
"""One agent batch, as the state's metrics: the metrics route answers 200 with the token."""


def make_state(
    session: ReviewSession, ifrs: Taxonomy, tmp_path: Path, export: Path | None = None
) -> AppState:
    return AppState(
        session=session,
        rules=ChartRules.load(ifrs),
        taxonomy=ifrs,
        store=MappingStore(tmp_path / "private" / "mappings"),
        releases=ReleaseStore(tmp_path / "private" / "releases"),
        events=EventLog(),
        token=secrets.token_urlsafe(32),
        file_name="tb_small_usd.csv",
        notes=(IngestNote(row=23, message="totals row skipped"),),
        export_path=export,
        propose_summary="No saved mappings for client 'sample_sal'.",
        metrics=RunMetrics("t" * 32, datetime(2026, 11, 6, 9, 0, tzinfo=UTC), (RECORD,)),
    )


@pytest.fixture
def state(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> AppState:
    return make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)


@pytest.fixture
def client(state: AppState) -> TestClient:
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


# Every /api route, with a body that reaches the handler; a test checks the list is complete.
ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/engagement", None),
    ("GET", "/api/queue", None),
    ("GET", "/api/statement-totals", None),
    ("GET", "/api/ai-review/status", None),
    ("POST", "/api/ai-review/chat", {"consent": True, "message": "Explain the warnings."}),
    ("POST", "/api/ai-review/apply/test", None),
    ("GET", "/api/statements", None),
    ("GET", "/api/statements/export", None),
    ("GET", "/api/accounts/411", None),
    ("GET", "/api/accounts/411/lines", None),
    ("POST", "/api/accounts/411/decision", {"action": "skip"}),
    ("POST", "/api/decisions/bulk", {"codes": [], "action": "approve"}),
    ("GET", "/api/release", None),
    ("POST", "/api/release/acknowledge", {"line_id": "pl.revenue"}),
    ("POST", "/api/sign-off", {"reviewer": "Zeina", "confirm": True}),
    ("GET", "/api/events", None),
    ("GET", "/api/metrics", None),
]


def test_the_route_list_covers_every_api_route(state: AppState) -> None:
    app = create_app(state)
    # An included router appears as one entry wrapping the original APIRouter.
    flat = [
        r
        for entry in app.routes
        for r in getattr(getattr(entry, "original_router", None), "routes", [entry])
    ]
    served = {
        (method, route.path)
        for route in flat
        for method in getattr(route, "methods", ())
        if getattr(route, "path", "").startswith("/api")
    }
    listed = {
        (m, p.replace("/411", "/{code}").replace("/test", "/{proposal_id}")) for m, p, _ in ROUTES
    }
    assert served == listed


def test_ai_review_explains_context_and_applies_only_confirmed_mapping_suggestions(
    client: TestClient, state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeChatClient:
        model = "fake-haiku"

        def complete(self, request: Any) -> LLMReply:
            self.request = request
            return LLMReply(
                text=(
                    '{"answer":"The trial balance is in scope.",'
                    '"follow_up_questions":["Is this the final account treatment?"],'
                    '"mapping_proposals":[{"account_code":"444",'
                    '"category_id":"category.payables","subcategory":"Taxes payable",'
                    '"section":null,"reason":"The account is explicitly tax payable."}]}'
                ),
                model=self.model,
                usage=LLMUsage(20, 15),
            )

    fake = FakeChatClient()
    monkeypatch.setenv("AUDITOR_AI_CLOUD_LLM_ENABLED", "true")
    monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", "sk-test-not-a-real-key")
    get_settings.cache_clear()
    monkeypatch.setattr(app_module, "make_ai_review_client", lambda _settings: fake)

    reply = client.post(
        "/api/ai-review/chat",
        json={"consent": True, "message": "Explain the tax payable mapping."},
    )
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["answer"] == "The trial balance is in scope."
    assert body["follow_up_questions"] == ["Is this the final account treatment?"]
    (proposal,) = body["mapping_proposals"]
    assert proposal["account_code"] == "444"
    assert proposal["category"] == "Payables"
    assert "Sample Trading SAL" not in fake.request.user
    assert "tb_small_usd.csv" not in fake.request.user

    applied = client.post("/api/ai-review/apply/" + proposal["proposal_id"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["row"]["mapping"]["state"] == "manual"
    assert applied.json()["row"]["mapping"]["category"] == "Payables"
    assert state.session.overrides["444"].target == "category.payables"
    assert state.events.for_code("444")[-1].action == "AI mapping applied"


def test_ai_review_keeps_a_readable_answer_when_reply_exceeds_limits(
    client: TestClient, state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeChatClient:
        def complete(self, _request: Any) -> LLMReply:
            body = {
                "answer": "Check the reporting period. " * 160,
                "follow_up_questions": [
                    "When was this workbook exported?",
                    "x" * 501,
                    "",
                    "Was the period closed?",
                    "Which currency is used?",
                    "Can you share the journal details?",
                ],
                "mapping_proposals": [
                    {"account_code": "444"},
                    {
                        "account_code": "444",
                        "category_id": "category.payables",
                        "subcategory": "Taxes payable",
                        "section": None,
                        "reason": "The account is explicitly tax payable.",
                    },
                ],
            }
            return LLMReply(text=json.dumps(body), model="fake-haiku", usage=LLMUsage(20, 15))

    monkeypatch.setenv("AUDITOR_AI_CLOUD_LLM_ENABLED", "true")
    monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", "sk-test-not-a-real-key")
    get_settings.cache_clear()
    monkeypatch.setattr(app_module, "make_ai_review_client", lambda _settings: FakeChatClient())

    response = client.post(
        "/api/ai-review/chat", json={"consent": True, "message": "Check for possible issues."}
    )
    assert response.status_code == 200, response.text
    reply = response.json()
    assert reply["answer"].startswith("Check the reporting period.")
    assert reply["answer"].endswith("…")
    assert len(reply["answer"]) <= 4000
    assert reply["follow_up_questions"] == [
        "When was this workbook exported?",
        "Was the period closed?",
        "Which currency is used?",
    ]
    (proposal,) = reply["mapping_proposals"]
    assert proposal["account_code"] == "444"
    assert "444" not in state.session.overrides


def test_ai_review_requires_explicit_consent_before_sending_data(client: TestClient) -> None:
    response = client.post(
        "/api/ai-review/chat", json={"consent": False, "message": "Review this workbook."}
    )
    assert response.status_code == 422


def test_ai_review_response_schema_uses_the_supported_anthropic_subset(
    api_schema_check: Any,
) -> None:
    api_schema_check(reply_schema())


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[r[1] for r in ROUTES])
def test_every_api_route_needs_the_token(
    state: AppState, method: str, path: str, body: dict[str, Any] | None
) -> None:
    bare = TestClient(create_app(state))
    missing = bare.request(method, path, json=body)
    assert missing.status_code == 401
    assert missing.content == b""
    wrong = bare.request(method, path, json=body, headers={TOKEN_HEADER: "x" * len(state.token)})
    assert wrong.status_code == 401
    right = bare.request(method, path, json=body, headers={TOKEN_HEADER: state.token})
    assert right.status_code not in (401, 403), right.text
    if method == "GET":
        assert right.status_code == (409 if path.startswith("/api/statements") else 200)


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[r[1] for r in ROUTES])
def test_every_api_route_refuses_a_foreign_origin(
    client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    foreign = client.request(method, path, json=body, headers={"Origin": EVIL})
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "forbidden origin"}
    own = client.request(method, path, json=body, headers={"Origin": OWN})
    assert own.status_code != 403
    none = client.request(method, path, json=body)
    assert none.status_code != 403


def test_every_response_carries_the_security_headers(client: TestClient) -> None:
    for path in ("/api/queue", "/api/nowhere", "/nowhere"):
        response = client.get(path)
        assert response.headers["Content-Security-Policy"] == (
            "default-src 'self'; frame-ancestors 'none'"
        )
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        if path.startswith("/api"):
            assert response.headers["Cache-Control"] == "no-store"


def test_engagement_and_queue(client: TestClient) -> None:
    engagement = client.get("/api/engagement").json()
    assert engagement["entity"] == "Sample Trading SAL"
    assert engagement["period_end"] == "2025-12-31"
    assert engagement["currencies"] == ["USD"]
    assert engagement["reviewer"] == "Zeina"
    assert engagement["file_name"] == "tb_small_usd.csv"
    assert engagement["signed"] is False
    assert engagement["counts"]["auto_passed"] == 1
    assert engagement["counts"]["unproposed"] == 1
    assert engagement["counts"]["needs_review"] == 17
    rows = client.get("/api/queue").json()["rows"]
    assert len(rows) == 19
    assert rows[0]["code"] == "701"  # the hard-flagged row sorts first
    assert rows[0]["hard_flags"] == 1
    assert rows[0]["status"] == "needs_review"
    account = client.get("/api/accounts/531").json()
    assert account["row"]["status"] == "unproposed"
    assert account["row"]["abstain_reason"] == "the name alone does not say which asset"
    assert account["notes_count"] == 1
    assert account["events"] == []
    assert client.get("/api/accounts/999").status_code == 404
    options = client.get("/api/accounts/701/lines", params={"q": "revenue"}).json()
    assert [o["line_id"] for o in options] == ["pl.revenue"]
    assert options[0]["violates"] == []


def test_approve_moves_the_row_and_counts_by_exactly_one(client: TestClient) -> None:
    before = client.get("/api/engagement").json()["counts"]
    reply = client.post("/api/accounts/411/decision", json={"action": "approve"})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["row"]["status"] == "approved"
    assert body["counts"]["approved"] == before["approved"] + 1
    assert body["counts"]["needs_review"] == before["needs_review"] - 1
    events = client.get("/api/accounts/411").json()["events"]
    assert len(events) == 1
    assert events[0]["action"] == "approve"
    assert events[0]["who"] == "Zeina"


def test_correct_needs_a_note_and_records_old_and_new_lines(client: TestClient) -> None:
    without = client.post(
        "/api/accounts/701/decision", json={"action": "correct", "line_id": "pl.revenue"}
    )
    assert without.status_code == 422
    empty = client.post(
        "/api/accounts/701/decision",
        json={"action": "correct", "line_id": "pl.revenue", "note": ""},
    )
    assert empty.status_code == 422
    done = client.post(
        "/api/accounts/701/decision",
        json={"action": "correct", "line_id": "pl.revenue", "note": "sales, not cash"},
    )
    assert done.status_code == 200, done.text
    row = done.json()["row"]
    assert row["status"] == "approved"
    assert row["source"] == "human"
    assert row["line_id"] == "pl.revenue"
    assert "note: sales, not cash" in row["rationale"]
    event = client.get("/api/events").json()[-1]
    assert (event["old_line_id"], event["new_line_id"]) == (
        "sofp.cash_and_cash_equivalents",
        "pl.revenue",
    )
    assert event["note"] == "sales, not cash"


def test_a_correction_against_the_chart_rule_returns_the_warning_and_records_the_override(
    client: TestClient,
) -> None:
    done = client.post(
        "/api/accounts/701/decision",
        json={
            "action": "correct",
            "line_id": "sofp.cash_and_cash_equivalents",
            "note": "the client books sales here",
        },
    )
    assert done.status_code == 200, done.text
    (warning,) = done.json()["warnings"]
    assert warning.startswith("class 7 account cannot map to 'sofp.cash_and_cash_equivalents'")
    rationale = done.json()["row"]["rationale"]
    assert f"override: {warning} — note: the client books sales here" in rationale
    clean = client.post(
        "/api/accounts/701/decision",
        json={"action": "correct", "line_id": "pl.revenue", "note": "sales"},
    )
    assert clean.status_code == 200, clean.text
    assert clean.json()["warnings"] == []
    assert "override" not in clean.json()["row"]["rationale"]


def test_correct_to_a_non_leaf_line_is_400_with_the_sessions_message(
    client: TestClient,
) -> None:
    reply = client.post(
        "/api/accounts/701/decision",
        json={"action": "correct", "line_id": "sofp.assets", "note": "n"},
    )
    assert reply.status_code == 400
    assert "is not a leaf line" in reply.json()["detail"]


def test_reject_then_release_blocks_on_coverage(client: TestClient) -> None:
    assert client.post("/api/accounts/411/decision", json={"action": "reject"}).status_code == 200
    release = client.get("/api/release").json()
    coverage = next(g for g in release["gates"] if g["gate"] == "mapping_coverage")
    assert coverage["passed"] is False
    assert release["ready"] is False
    assert release["signed"] is False


def test_bulk_with_one_unknown_code_applies_nothing(client: TestClient) -> None:
    before = client.get("/api/engagement").json()["counts"]
    reply = client.post(
        "/api/decisions/bulk", json={"codes": ["411", "531", "999"], "action": "approve"}
    )
    assert reply.status_code == 400
    assert reply.json()["detail"] == "no proposal for: 531, 999"
    assert client.get("/api/engagement").json()["counts"] == before
    assert client.get("/api/events").json() == []
    good = client.post("/api/decisions/bulk", json={"codes": ["411", "401"], "action": "approve"})
    assert good.status_code == 200
    assert good.json()["applied"] == 2
    assert good.json()["counts"]["approved"] == before["approved"] + 2
    events = client.get("/api/events").json()
    assert [(e["action"], e["code"]) for e in events] == [("approve", "411"), ("approve", "401")]


def test_bulk_applies_a_repeated_code_once(client: TestClient) -> None:
    reply = client.post("/api/decisions/bulk", json={"codes": ["411", "411"], "action": "approve"})
    assert reply.status_code == 200
    assert reply.json()["applied"] == 1
    assert len(client.get("/api/events").json()) == 1
    row = client.get("/api/accounts/411").json()["row"]
    assert row["rationale"].count("[approved by Zeina]") == 1


def approve_everything(client: TestClient) -> None:
    rows = client.get("/api/queue").json()["rows"]
    pending = [r["code"] for r in rows if r["status"] == "needs_review" and r["code"] != "701"]
    bulk = client.post("/api/decisions/bulk", json={"codes": pending, "action": "approve"})
    assert bulk.status_code == 200, bulk.text
    for code, line in (("701", "pl.revenue"), ("531", "sofp.cash_and_cash_equivalents")):
        reply = client.post(
            f"/api/accounts/{code}/decision",
            json={"action": "correct", "line_id": line, "note": "checked against the ledger"},
        )
        assert reply.status_code == 200, reply.text


def test_release_with_a_prior_year_lists_moves_until_all_are_acknowledged(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    tmp_path: Path,
) -> None:
    doubled = TrialBalance(
        entity=sample_tb.entity,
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
            for r in sample_tb.rows
        ),
    )
    prior = PriorYear(build_statements(doubled, sample_mappings, ifrs))
    state = make_state(make_session(sample_tb, sample_truth, ifrs, prior), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    approve_everything(client)
    release = client.get("/api/release").json()
    assert release["moves"]
    assert all(m["acknowledged"] is False for m in release["moves"])
    assert release["ready"] is False
    first = release["moves"][0]["line_id"]
    after_one = client.post("/api/release/acknowledge", json={"line_id": first}).json()
    assert [m["acknowledged"] for m in after_one["moves"]].count(True) == 1
    assert after_one["ready"] is False
    last = client.get("/api/events").json()[-1]
    assert last["action"] == "acknowledge"
    assert (last["old_line_id"], last["new_line_id"]) == (first, first)
    for move in after_one["moves"][1:]:
        client.post("/api/release/acknowledge", json={"line_id": move["line_id"]})
    final = client.get("/api/release").json()
    assert all(m["acknowledged"] for m in final["moves"])
    assert final["ready"] is True
    bad = client.post("/api/release/acknowledge", json={"line_id": "no.such.line"})
    assert bad.status_code == 400


def test_sign_off_checks_name_and_confirm_then_writes_and_locks(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    export = tmp_path / "signed.xlsx"
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path, export)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    too_early = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert too_early.status_code == 409
    approve_everything(client)
    assert client.get("/api/release").json()["ready"] is True
    wrong_name = client.post("/api/sign-off", json={"reviewer": "Someone", "confirm": True})
    assert wrong_name.status_code == 403
    unconfirmed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": False})
    assert unconfirmed.status_code == 422
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    body = signed.json()
    for key in ("mappings_path", "statements_path", "signoff_path"):
        assert Path(body[key]).is_file()
        assert Path(body[key]).is_relative_to(tmp_path / "private")
    assert body["export_path"] == str(export)
    assert export.is_file()
    saved = state.store.load_latest("sample_sal")
    assert saved is not None
    assert body["mappings_version"] == saved.version
    assert client.get("/api/engagement").json()["signed"] is True
    again = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert again.status_code == 409
    after = client.post("/api/accounts/411/decision", json={"action": "approve"})
    assert after.status_code == 409
    assert after.json()["detail"] == "already signed off"
    bulk = client.post("/api/decisions/bulk", json={"codes": [], "action": "approve"})
    assert bulk.status_code == 409
    assert (
        client.post("/api/release/acknowledge", json={"line_id": "pl.revenue"}).status_code == 409
    )
    assert client.get("/api/events").json()[-1]["action"] == "sign-off"


def decisions_from(saved: ClientMappings) -> list[MappingDecision]:
    """The saved mappings as final decisions, to rebuild the statements they describe."""
    return [
        MappingDecision(
            account=AccountRef(code=e.account_code, name=e.account_name),
            target_line_id=e.target_line_id,
            confidence=1.0,
            rationale="saved",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for e in saved.entries
    ]


def test_a_correction_racing_a_sign_off_leaves_one_release_matching_the_saved_mappings(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    ifrs: Taxonomy,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two requests at once, a correction and the sign-off (Codex audit item 2). Whatever the
    order, there is exactly one release and the mappings saved with it rebuild exactly the
    statements that were signed. ``finalize_sign_off`` is wrapped to wait briefly for the
    correction, so without a lock the correction always lands between the gates and the save."""
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    approve_everything(client)
    real = app_module.finalize_sign_off
    gates_passed = threading.Event()  # the sign-off computed the gates and is about to save
    correction_done = threading.Event()

    def finalize_after_waiting(*args: Any, **kwargs: Any) -> Any:
        gates_passed.set()
        correction_done.wait(0.5)  # under the lock the correction cannot finish: time out
        return real(*args, **kwargs)

    monkeypatch.setattr(app_module, "finalize_sign_off", finalize_after_waiting)
    barrier = threading.Barrier(2)
    replies: dict[str, int] = {}

    def correct() -> None:
        barrier.wait()
        assert gates_passed.wait(5)  # send the correction into the sign-off's window
        reply = client.post(
            "/api/accounts/411/decision",
            json={"action": "correct", "line_id": "sofp.inventories", "note": "reclassified"},
        )
        replies["correct"] = reply.status_code
        correction_done.set()

    def sign() -> None:
        barrier.wait()
        reply = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
        replies["sign"] = reply.status_code

    threads = [threading.Thread(target=correct), threading.Thread(target=sign)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert replies["sign"] == 200
    assert replies["correct"] in (200, 409)  # before the sign-off, or refused after it
    assert state.releases.periods("sample_sal") == [sample_tb.period_end]
    assert state.store.periods("sample_sal") == [sample_tb.period_end]
    release = state.releases.load("sample_sal", sample_tb.period_end)
    saved = state.store.load("sample_sal", sample_tb.period_end)
    rebuilt = try_release(sample_tb, decisions_from(saved), ifrs, None).statements
    assert rebuilt is not None
    assert statements_digest(rebuilt) == release.signoff.statements_sha256


def test_a_failed_export_still_signs_off_and_a_second_post_retries_the_export(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """Export into a folder that does not exist: the sign-off is saved and locked, the reply
    carries ``export_error``; once the folder exists, posting the sign-off again exports and
    clears the error without rewriting the three files; a third post is 409 as usual."""
    export = tmp_path / "missing" / "signed.xlsx"
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path, export)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    approve_everything(client)
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    body = signed.json()
    assert body["export_error"] is not None
    assert "signed.xlsx" in body["export_error"]
    assert body["export_path"] == str(export)
    assert not export.exists()
    saved = [Path(body[k]) for k in ("mappings_path", "statements_path", "signoff_path")]
    assert all(p.is_file() for p in saved)
    before = [p.read_bytes() for p in saved]
    assert client.get("/api/engagement").json()["signed"] is True
    assert client.get("/api/release").json()["signed"] is True
    locked = client.post("/api/accounts/411/decision", json={"action": "approve"})
    assert locked.status_code == 409
    export.parent.mkdir()
    retried = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert retried.status_code == 200, retried.text
    assert retried.json()["export_error"] is None
    assert retried.json()["mappings_version"] == body["mappings_version"]
    assert export.is_file()
    assert [p.read_bytes() for p in saved] == before
    again = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert again.status_code == 409
    actions = [e["action"] for e in client.get("/api/events").json()]
    assert actions.count("sign-off") == 1
    assert actions[-1] == "export"


def test_engagement_carries_the_empty_queue_reason_only_when_nothing_was_proposed(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    proposed = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    with_proposals = TestClient(create_app(proposed), headers={TOKEN_HEADER: proposed.token})
    assert with_proposals.get("/api/engagement").json()["empty_reason"] is None
    bare = ReviewSession(sample_tb, [], ifrs, reviewer="Zeina", client_id="sample_sal")
    state = make_state(bare, ifrs, tmp_path)
    assert (state.agent_ran, state.saved_found) == (False, False)  # the defaults
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    engagement = client.get("/api/engagement").json()
    assert engagement["counts"]["needs_review"] == 0
    assert engagement["counts"]["unproposed"] == 19
    assert "--agent" in engagement["empty_reason"]
    assert "no saved mappings" in engagement["empty_reason"]


def test_a_store_that_refuses_the_save_is_409_without_the_path(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """A mappings file for the period already exists (an earlier sign-off): the store raises
    ``SavedMappingsError`` naming the path, which holds the client id. The route must turn it
    into a 409 with a constant message, so nothing reaches uvicorn's error log or the page."""
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    existing = state.store.path_for("sample_sal", sample_tb.period_end)
    existing.parent.mkdir(parents=True)
    existing.write_text("client_id: sample_sal", encoding="utf-8")
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    approve_everything(client)
    reply = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert reply.status_code == 409
    assert reply.json()["detail"] == "the release could not be saved: a file for this period exists"
    assert "sample_sal" not in reply.text
    assert str(tmp_path) not in reply.text
    assert state.signed is None
    assert client.get("/api/engagement").json()["signed"] is False
    assert not (tmp_path / "private" / "releases").exists()  # refused before any release write


def _walk(node: Any, path: str = "") -> list[tuple[str, Any]]:
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _walk(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _walk(v, f"{path}[{i}]")]
    return [(path, node)]


def test_no_amount_in_any_json_response_is_a_number(client: TestClient) -> None:
    approve_everything(client)
    bodies = [
        client.get(path).json()
        for path in ("/api/engagement", "/api/queue", "/api/accounts/512", "/api/release")
    ]
    bodies.append(client.post("/api/accounts/411/decision", json={"action": "approve"}).json())
    seen_amounts = 0
    for body in bodies:
        for path, value in _walk(body):
            leaf = path.rsplit(".", 1)[-1]
            if leaf in ("debit", "credit", "closing"):
                assert isinstance(value, str), path
                seen_amounts += 1
            elif isinstance(value, float):
                assert leaf == "confidence", path
            elif isinstance(value, int) and not isinstance(value, bool):
                assert (
                    leaf in ("hard_flags", "notes_count", "applied")
                    or ".counts." in path
                    or ".mapping_progress." in path
                ), path
    assert seen_amounts > 0


def test_the_app_module_never_logs() -> None:
    source = Path(app_module.__file__).read_text(encoding="utf-8")
    assert "logging" not in source
    assert "print(" not in source


def test_unknown_action_and_extra_fields_are_422(client: TestClient) -> None:
    assert client.post("/api/accounts/411/decision", json={"action": "delete"}).status_code == 422
    assert (
        client.post(
            "/api/accounts/411/decision", json={"action": "approve", "amount": "1"}
        ).status_code
        == 422
    )
    assert client.post("/api/accounts/999/decision", json={"action": "approve"}).status_code == 404
    assert client.get("/api/accounts/999/lines").status_code == 404
    too_long = {"action": "correct", "line_id": "pl.revenue", "note": "x" * 501}
    assert client.post("/api/accounts/411/decision", json=too_long).status_code == 422
    assert MappingStatus.APPROVED.value == "approved"  # the wire status strings are the domain's


def test_the_page_and_its_assets_need_no_token_and_nothing_else_is_served(state: AppState) -> None:
    bare = TestClient(create_app(state))
    page = bare.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    assert page.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert "Cache-Control" not in page.headers
    assert '<script src="./static/app.js">' in page.text
    css = bare.get("/static/app.css")
    assert css.status_code == 200
    assert css.headers["content-type"] == "text/css; charset=utf-8"
    js = bare.get("/static/app.js")
    assert js.status_code == 200
    assert js.headers["content-type"] == "text/javascript; charset=utf-8"
    assert js.headers["Cache-Control"] == "no-cache"
    assert "X-Review-Token" in js.text
    for name in ("index.html", "..%2Fapp.py", "app.py", "nope.css"):
        assert bare.get(f"/static/{name}").status_code == 404, name
    assert bare.get("/docs").status_code == 404
    assert bare.get("/openapi.json").status_code == 404


def test_metrics_route_serves_the_run_as_text_amounts_and_404_without_a_run(
    state: AppState, sample_truth: dict[str, str]
) -> None:
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    with_run = state.metrics
    state.metrics = None
    assert client.get("/api/metrics").status_code == 404
    assert client.get("/api/metrics").json()["detail"] == "the agent did not run in this session"
    state.metrics = with_run
    reply = client.get("/api/metrics")
    assert reply.status_code == 200
    body = reply.json()
    assert body["trace_id"] == "t" * 32
    assert body["cost"] == "0"
    assert isinstance(body["cost"], str)
    for path, value in _walk(body):
        leaf = path.rsplit(".", 1)[-1]
        assert leaf not in ("debit", "credit", "amount")
        if isinstance(value, float):
            assert leaf in ("latency_s", "p50_latency_s", "p95_latency_s"), path
    text = reply.text
    assert not any(f'"{code}"' in text for code in sample_truth)
    assert reply.headers["Cache-Control"] == "no-store"


def test_the_demo_curl_line_is_refused_as_the_script_says(state: AppState) -> None:
    """The foreign-origin request of docs/demo.md, replayed header for header: 403 with the
    token, 401 without it. PowerShell does not read a backslash as an escape inside double
    quotes, so a body written with backslash-quotes arrives unparsable and is answered 422
    before the guard speaks; the line must carry none."""
    text = DEMO.read_text(encoding="utf-8")
    line = next(row for row in text.splitlines() if row.startswith("curl.exe "))
    assert '\\"' not in line, "PowerShell passes a backslash-quote literally: the reply is 422"
    (method,) = re.findall(r"-X (\w+)", line)
    (path,) = re.findall(r"http://127\.0\.0\.1:\d+(/\S+)", line)
    headers = dict(re.findall(r'-H "([^:"]+): ([^"]+)"', line))
    assert headers[TOKEN_HEADER] == "<token>"
    bare = TestClient(create_app(state))
    with_token = bare.request(method, path, headers=headers | {TOKEN_HEADER: state.token})
    assert with_token.status_code == 403
    assert with_token.json() == {"detail": "forbidden origin"}
    del headers[TOKEN_HEADER]
    assert bare.request(method, path, headers=headers).status_code == 401


def test_the_demo_reject_step_fails_the_gate_the_script_names(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """Part (b) of docs/demo.md, replayed on a queue where the model proposed every account
    (the rehearsal of 12 Nov 2026: 19 of 19). A rejected account still has a mapping, so
    `mapping_coverage` passes; `mappings_final` is the gate that fails, for the rejected
    account and for every account still waiting. The script used to name `mapping_coverage`,
    which fails only for an account with no proposal at all (an abstention, a failed batch).
    The gate and the detail are read from the script; so is the way back to all PASS."""
    text = DEMO.read_text(encoding="utf-8")
    part_b = text[text.index("## (b)") : text.index("## (c)")]
    step_1 = part_b[part_b.index("1. ") : part_b.index("2. ")]
    (named,) = re.findall(r"`(\w+)` FAILS", step_1)
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    proposals = [agent(code, names[code], line, 0.9, True) for code, line in sample_truth.items()]
    rules = ChartRules.load(ifrs)
    session = ReviewSession(
        sample_tb,
        triage_all(sample_tb, proposals, rules),
        ifrs,
        reviewer="Zeina",
        client_id="sample_sal",
        rules=rules,
    )
    state = make_state(session, ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert client.post("/api/accounts/411/decision", json={"action": "reject"}).status_code == 200
    release = client.get("/api/release").json()
    failing = {g["gate"]: g["details"] for g in release["gates"] if not g["passed"]}
    assert set(failing) == {named}
    (detail,) = re.findall(r"`<code>: ([^`]+)`", step_1)
    assert f"411: {detail}" in failing[named]
    assert release["ready"] is False
    # Step 3 of the script: approve the rejected account, then everything still waiting.
    assert client.post("/api/accounts/411/decision", json={"action": "approve"}).status_code == 200
    assert not client.get("/api/release").json()["ready"], "the others are still needs_review"
    rows = client.get("/api/queue").json()["rows"]
    waiting = [r["code"] for r in rows if r["status"] == "needs_review"]
    bulk = client.post("/api/decisions/bulk", json={"codes": waiting, "action": "approve"})
    assert bulk.status_code == 200, bulk.text
    release = client.get("/api/release").json()
    assert all(g["passed"] for g in release["gates"])
    assert release["ready"] is True
