"""Uploading into an audit firm with sign-in on (ADR 0009): a member uploads, the review records
their Google email, each firm's files stay in its own folder, and nobody else gets in."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from auditor_ai import cli
from auditor_ai.web.app import TOKEN_HEADER
from fake_supabase import (
    ALICE,
    BILAL,
    CARLA,
    TOKEN,
    Clock,
    FakeSupabase,
    auth_app,
    browser,
    create_firm,
    sign_in,
)

TRIAL_BALANCE = b"""Code,Name,Debit,Credit
512001,Bank,100,0
101001,Share capital,0,70
701001,Sales,0,30
"""


@pytest.fixture
def private_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def fake() -> FakeSupabase:
    return FakeSupabase(Clock())


@pytest.fixture
def app(private_dir: Path, fake: FakeSupabase) -> Any:
    return auth_app(fake, fake.clock)[0]


def person(app: Any, fake: FakeSupabase, user: Any) -> TestClient:
    client = browser(app)
    sign_in(client, fake, user)
    return client


def upload(client: TestClient, firm: str | None, **params: Any) -> Any:
    query: dict[str, Any] = {"filename": "tb.csv", "currency": "USD", "year": 2025, **params}
    if firm is not None:
        query["firm_id"] = firm
    return client.post(
        "/upload",
        params=query,
        headers={"Origin": "http://testserver"},
        content=TRIAL_BALANCE,
    )


def open_review(client: TestClient, reply: Any) -> tuple[str, dict[str, str]]:
    assert reply.status_code == 200, reply.text
    route, token = reply.json()["url"].split("#token=")
    return route, {TOKEN_HEADER: token}


def add_member(owner: TestClient, member: TestClient, firm: str, email: str) -> None:
    invitation = owner.post(f"/firms/{firm}/invitations", json={"email": email}).json()["id"]
    assert member.post(f"/invitations/{invitation}/accept").status_code == 200


@pytest.mark.integration
def test_a_member_uploads_and_the_review_records_their_email(
    app: Any, fake: FakeSupabase, private_dir: Path
) -> None:
    alice = person(app, fake, ALICE)
    firm = create_firm(alice)
    route, headers = open_review(alice, upload(alice, firm, reviewer="Typed Name"))
    engagement = alice.get(route + "api/engagement", headers=headers).json()
    assert engagement["reviewer"] == ALICE.email  # the typed name is ignored
    assert (private_dir / "orgs" / firm / "exports").is_dir()
    assert not (private_dir / "exports").exists()


@pytest.mark.integration
def test_each_firm_keeps_its_own_folder(app: Any, fake: FakeSupabase, private_dir: Path) -> None:
    alice = person(app, fake, ALICE)
    first, second = create_firm(alice, "First"), create_firm(alice, "Second")
    for firm in (first, second):
        route, headers = open_review(alice, upload(alice, firm, company_id="same-client"))
        reply = alice.post(
            route + "api/accounts/512001/decision",
            headers=headers,
            json={"action": "correct", "line_id": "category.expenses", "note": "synthetic"},
        )
        assert reply.status_code == 200, reply.text
    assert sorted(p.name for p in (private_dir / "orgs").iterdir()) == sorted([first, second])
    for firm in (first, second):
        assert (private_dir / "orgs" / firm / "statement-overrides.sqlite3").is_file()
    assert not (private_dir / "statement-overrides.sqlite3").exists()


@pytest.mark.integration
def test_uploading_needs_a_sign_in_and_a_firm_you_belong_to(app: Any, fake: FakeSupabase) -> None:
    anonymous = browser(app)
    assert upload(anonymous, None).status_code == 401
    inspect = anonymous.post(
        "/inspect", params={"filename": "tb.csv"}, headers={"Origin": "http://testserver"}
    )
    assert inspect.status_code == 401

    alice = person(app, fake, ALICE)
    firm = create_firm(alice)
    no_firm = upload(alice, None)
    assert no_firm.status_code == 422
    assert no_firm.json() == {"detail": "Choose a firm first."}

    carla = person(app, fake, CARLA)
    stranger = upload(carla, firm)
    assert stranger.status_code == 403
    assert stranger.json() == {"detail": "You are not a member of this firm."}
    assert upload(alice, "../../etc").status_code == 422  # a firm id is a UUID, never a path


@pytest.mark.integration
def test_a_review_is_for_its_uploader_only(app: Any, fake: FakeSupabase) -> None:
    alice, bilal = person(app, fake, ALICE), person(app, fake, BILAL)
    firm = create_firm(alice)
    add_member(alice, bilal, firm, BILAL.email)
    route, headers = open_review(alice, upload(alice, firm))
    assert alice.get(route + "api/queue", headers=headers).status_code == 200
    # Bilal is in the firm and even holds the review's token, but did not open this review.
    other = bilal.get(route + "api/queue", headers=headers)
    assert other.status_code == 403
    assert other.json() == {"detail": "This review was opened by another user."}
    assert TestClient(app).get(route + "api/queue", headers=headers).status_code == 401


@pytest.mark.integration
def test_a_removed_member_is_locked_out_of_their_open_review(app: Any, fake: FakeSupabase) -> None:
    alice, bilal = person(app, fake, ALICE), person(app, fake, BILAL)
    firm = create_firm(alice)
    add_member(alice, bilal, firm, BILAL.email)
    route, headers = open_review(bilal, upload(bilal, firm))
    assert bilal.get(route + "api/queue", headers=headers).status_code == 200
    assert alice.delete(f"/firms/{firm}/members/{BILAL.user_id}").status_code == 204
    locked = bilal.get(route + "api/queue", headers=headers)
    assert locked.status_code == 403
    assert upload(bilal, firm).status_code == 403


@pytest.mark.integration
def test_signing_out_closes_the_open_review(app: Any, fake: FakeSupabase) -> None:
    alice = person(app, fake, ALICE)
    firm = create_firm(alice)
    route, headers = open_review(alice, upload(alice, firm))
    assert alice.post("/auth/logout").status_code == 204
    assert alice.get(route + "api/queue", headers=headers).status_code == 401


@pytest.mark.integration
def test_without_sign_in_the_upload_works_as_before(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auditor_ai.web.upload import upload_app  # noqa: PLC0415

    client = TestClient(upload_app(TOKEN), headers={TOKEN_HEADER: TOKEN})
    assert client.get("/account").status_code == 404  # the page reads this as "sign-in off"
    route, headers = open_review(client, upload(client, None, reviewer="Zeina"))
    assert client.get(route + "api/engagement", headers=headers).json()["reviewer"] == "Zeina"
    assert (private_dir / "exports").is_dir()
    assert not (private_dir / "orgs").exists()
    assert cli._context().store.root == private_dir / "mappings"
