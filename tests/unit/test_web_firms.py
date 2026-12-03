"""Audit firms: create, invite, accept, decline, revoke, remove; input checked before Supabase
is called, and every refusal turned into a fixed message."""

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fake_supabase import (
    ALICE,
    BILAL,
    CARLA,
    Clock,
    FakeSupabase,
    auth_app,
    browser,
    create_firm,
    sign_in,
)


@pytest.fixture
def fake() -> FakeSupabase:
    return FakeSupabase(Clock())


@pytest.fixture
def app(fake: FakeSupabase) -> Any:
    return auth_app(fake, fake.clock)[0]


def person(app: Any, fake: FakeSupabase, user: Any) -> TestClient:
    client = browser(app)
    sign_in(client, fake, user)
    return client


@pytest.fixture
def alice(app: Any, fake: FakeSupabase) -> TestClient:
    return person(app, fake, ALICE)


@pytest.fixture
def bilal(app: Any, fake: FakeSupabase) -> TestClient:
    return person(app, fake, BILAL)


def account(client: TestClient) -> dict[str, Any]:
    reply = client.get("/account")
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


def invite(owner: TestClient, firm: str, email: str) -> Any:
    return owner.post(f"/firms/{firm}/invitations", json={"email": email})


def test_a_new_user_has_no_firm_and_no_invitation(alice: TestClient) -> None:
    assert account(alice) == {
        "signed_in": True,
        "email": ALICE.email,
        "firms": [],
        "invitations": [],
    }


def test_the_creator_owns_the_new_firm(alice: TestClient) -> None:
    firm = create_firm(alice, "  Synthetic Audit SAL ")
    assert account(alice)["firms"] == [{"id": firm, "name": "Synthetic Audit SAL", "role": "owner"}]


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "Firm\x00", "Firm\u202eLAS", "Firm\u200b"])
def test_a_bad_firm_name_never_reaches_supabase(
    alice: TestClient, fake: FakeSupabase, name: str
) -> None:
    reply = alice.post("/firms", json={"name": name})
    assert reply.status_code == 422
    assert "create_firm" not in fake.calls


def test_an_unknown_field_is_refused(alice: TestClient) -> None:
    assert alice.post("/firms", json={"name": "Firm", "owner": "x"}).status_code == 422


def test_the_whole_invitation_round_trip(alice: TestClient, bilal: TestClient) -> None:
    firm = create_firm(alice)
    reply = invite(alice, firm, "  Bilal@Firm.TEST ")
    assert reply.status_code == 200, reply.text
    invitation = reply.json()["id"]
    roster = alice.get(f"/firms/{firm}/roster").json()
    assert roster["invitations"] == [{"id": invitation, "email": BILAL.email}]

    waiting = account(bilal)["invitations"]
    assert waiting == [
        {"id": invitation, "firm_name": "Synthetic Audit SAL", "invited_by": ALICE.email}
    ]
    accepted = bilal.post(f"/invitations/{invitation}/accept")
    assert accepted.json() == {"id": firm}
    assert account(bilal)["firms"] == [
        {"id": firm, "name": "Synthetic Audit SAL", "role": "member"}
    ]
    assert account(bilal)["invitations"] == []
    members = alice.get(f"/firms/{firm}/roster").json()["members"]
    assert {(m["email"], m["role"]) for m in members} == {
        (ALICE.email, "owner"),
        (BILAL.email, "member"),
    }


def test_an_invitation_is_used_once(alice: TestClient, bilal: TestClient) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    assert bilal.post(f"/invitations/{invitation}/accept").status_code == 200
    again = bilal.post(f"/invitations/{invitation}/accept")
    assert again.status_code == 404
    assert again.json() == {"detail": "Not found. It may have been removed or already used."}


def test_someone_else_cannot_accept_your_invitation(
    app: Any, fake: FakeSupabase, alice: TestClient
) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    carla = person(app, fake, CARLA)
    assert carla.post(f"/invitations/{invitation}/accept").status_code == 404
    assert account(carla)["firms"] == []


def test_a_declined_invitation_disappears(alice: TestClient, bilal: TestClient) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    assert bilal.post(f"/invitations/{invitation}/decline").status_code == 204
    assert account(bilal)["invitations"] == []
    assert bilal.post(f"/invitations/{invitation}/decline").status_code == 404


def test_the_owner_can_cancel_an_invitation(alice: TestClient, bilal: TestClient) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    assert alice.delete(f"/firms/{firm}/invitations/{invitation}").status_code == 204
    assert account(bilal)["invitations"] == []
    assert alice.delete(f"/firms/{firm}/invitations/{invitation}").status_code == 404


@pytest.mark.parametrize(
    "email", ["", "bilal", "bilal@firm", "a b@firm.test", "x@" + "y" * 250 + ".test"]
)
def test_a_bad_email_never_reaches_supabase(
    alice: TestClient, fake: FakeSupabase, email: str
) -> None:
    firm = create_firm(alice)
    assert invite(alice, firm, email).status_code == 422
    assert "invite" not in fake.calls


def test_inviting_twice_or_a_member_is_refused(alice: TestClient) -> None:
    firm = create_firm(alice)
    assert invite(alice, firm, BILAL.email).status_code == 200
    twice = invite(alice, firm, BILAL.email)
    assert twice.status_code == 409
    assert twice.json() == {"detail": "That person is already a member or already invited."}
    assert invite(alice, firm, ALICE.email).status_code == 409


def test_a_member_cannot_manage_the_firm(alice: TestClient, bilal: TestClient) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    bilal.post(f"/invitations/{invitation}/accept")
    for reply in (
        bilal.get(f"/firms/{firm}/roster"),
        invite(bilal, firm, CARLA.email),
        bilal.delete(f"/firms/{firm}/members/{ALICE.user_id}"),
    ):
        assert reply.status_code == 403
        assert reply.json() == {"detail": "Only the firm's owner can do that."}


def test_a_stranger_learns_nothing_about_a_firm(
    app: Any, fake: FakeSupabase, alice: TestClient
) -> None:
    firm = create_firm(alice)
    carla = person(app, fake, CARLA)
    assert carla.get(f"/firms/{firm}/roster").status_code == 404
    assert carla.get(f"/firms/{uuid4()}/roster").status_code == 404  # same answer
    assert invite(carla, firm, "x@y.test").status_code == 404


def test_the_owner_removes_a_member_but_not_themselves(
    alice: TestClient, bilal: TestClient
) -> None:
    firm = create_firm(alice)
    invitation = invite(alice, firm, BILAL.email).json()["id"]
    bilal.post(f"/invitations/{invitation}/accept")
    assert alice.delete(f"/firms/{firm}/members/{BILAL.user_id}").status_code == 204
    assert account(bilal)["firms"] == []
    assert alice.delete(f"/firms/{firm}/members/{ALICE.user_id}").status_code == 404
    assert account(alice)["firms"][0]["role"] == "owner"


def test_the_firm_limit_is_reported(alice: TestClient) -> None:
    for n in range(20):
        create_firm(alice, f"Firm {n}")
    reply = alice.post("/firms", json={"name": "One too many"})
    assert reply.status_code == 409
    assert "20 firms per owner" in reply.json()["detail"]


def test_ids_in_the_path_must_be_uuids(alice: TestClient, fake: FakeSupabase) -> None:
    assert alice.get("/firms/../../etc/roster").status_code == 404
    assert alice.get("/firms/not-a-uuid/roster").status_code == 422
    assert alice.post("/invitations/1/accept").status_code == 422
    assert "firm_roster" not in fake.calls


def test_firm_routes_need_a_sign_in(app: Any) -> None:
    anonymous = browser(app)
    assert anonymous.post("/firms", json={"name": "Firm"}).status_code == 401
    assert anonymous.get(f"/firms/{uuid4()}/roster").status_code == 401
    assert anonymous.post(f"/invitations/{uuid4()}/accept").status_code == 401


def test_an_unexpected_reply_shape_is_a_503(alice: TestClient, fake: FakeSupabase) -> None:
    firm = create_firm(alice)
    fake._firm_roster = lambda user, target_firm: {"members": "everyone"}  # type: ignore[method-assign]
    reply = alice.get(f"/firms/{firm}/roster")
    assert reply.status_code == 503
    assert reply.json() == {"detail": "The sign-in service is unavailable. Try again shortly."}
