"""Google sign-in through Supabase: the config gate, the sign-in round trip, sessions, refresh,
sign-out, and the per-run token in front of every route that is not a page or a redirect."""

import urllib.parse
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr

from auditor_ai.config import Settings
from auditor_ai.web.app import TOKEN_HEADER
from auditor_ai.web.auth import (
    FLOW_COOKIE,
    MAX_FLOWS,
    SESSION_COOKIE,
    Auth,
    AuthConfig,
    AuthConfigError,
    ReviewAccess,
)
from auditor_ai.web.supabase import SupabaseError
from fake_supabase import (
    ALICE,
    SUPABASE,
    Clock,
    FakeSupabase,
    FakeUser,
    auth_app,
    browser,
    sign_in,
)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake(clock: Clock) -> FakeSupabase:
    return FakeSupabase(clock)


@pytest.fixture
def app_and_auth(fake: FakeSupabase, clock: Clock) -> tuple[Any, Auth]:
    return auth_app(fake, clock)


@pytest.fixture
def client(app_and_auth: tuple[Any, Auth]) -> TestClient:
    return browser(app_and_auth[0])


def account(client: TestClient) -> dict[str, Any]:
    reply = client.get("/account")
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


def set_cookies(reply: Any) -> list[str]:
    return [v for k, v in reply.headers.multi_items() if k.lower() == "set-cookie"]


# --- configuration --------------------------------------------------------------------------


def settings(**values: Any) -> Settings:
    return Settings(auth_provider="supabase", **values)


def test_sign_in_is_off_by_default() -> None:
    assert Settings().auth_provider == "none"
    assert AuthConfig.from_settings(Settings()) is None


@pytest.mark.parametrize(
    "url", ["https://abc.supabase.co", "https://abc.supabase.co/", "http://127.0.0.1:54321"]
)
def test_a_project_url_and_key_turn_sign_in_on(url: str) -> None:
    config = AuthConfig.from_settings(settings(supabase_url=url, supabase_anon_key="anon"))
    assert config is not None
    assert config.url == url.rstrip("/")
    assert config.session_hours == 8


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "abc.supabase.co",
        "http://abc.supabase.co",  # plain http leaves this machine
        "http://192.168.1.10:54321",
        "ftp://abc.supabase.co",
        "https://abc.supabase.co/rest/v1",
        "https://abc.supabase.co?x=1",
        "https://user@abc.supabase.co",
    ],
)
def test_a_bad_project_url_stops_the_app(url: str | None) -> None:
    with pytest.raises(AuthConfigError, match="AUDITOR_AI_SUPABASE_URL"):
        AuthConfig.from_settings(settings(supabase_url=url, supabase_anon_key="anon"))


@pytest.mark.parametrize("key", [None, "", "   "])
def test_a_missing_key_stops_the_app(key: str | None) -> None:
    with pytest.raises(AuthConfigError, match="AUDITOR_AI_SUPABASE_ANON_KEY"):
        AuthConfig.from_settings(
            settings(supabase_url="https://abc.supabase.co", supabase_anon_key=key)
        )


def test_from_config_builds_the_real_client() -> None:
    config = AuthConfig("https://abc.supabase.co", SecretStr("key-value-7f3a"), 4)
    auth = Auth.from_config(config, "http://127.0.0.1:8765/auth/callback")
    assert auth.client.url == "https://abc.supabase.co"
    assert auth.session_hours == 4
    assert "key-value-7f3a" not in repr(auth)


# --- the round trip -------------------------------------------------------------------------


def test_login_redirects_to_supabase_with_a_flow_cookie_for_the_callback_only(
    client: TestClient, fake: FakeSupabase
) -> None:
    reply = client.get("/auth/login", follow_redirects=False)
    assert reply.status_code == 303
    location = reply.headers["location"]
    assert location.startswith(SUPABASE + "/auth/v1/authorize?")
    assert "redirect_to=http://testserver/auth/callback" in urllib.parse.unquote(location)
    assert reply.headers["referrer-policy"] == "no-referrer"
    (cookie,) = set_cookies(reply)
    assert cookie.startswith(FLOW_COOKIE + "=")
    assert "HttpOnly" in cookie
    assert "Path=/auth/callback" in cookie
    assert "SameSite=lax" in cookie
    assert "Max-Age=600" in cookie
    assert len(fake.challenges) == 1


def test_a_finished_sign_in_sets_a_strict_session_cookie(
    client: TestClient, fake: FakeSupabase
) -> None:
    client.get("/auth/login", follow_redirects=False)
    reply = client.get(
        "/auth/callback", params={"code": fake.code_for(ALICE)}, follow_redirects=False
    )
    assert reply.headers["location"] == "/"
    cookies = set_cookies(reply)
    session = next(c for c in cookies if c.startswith(SESSION_COOKIE + "="))
    assert "HttpOnly" in session
    assert "SameSite=strict" in session
    assert "Path=/" in session
    assert f"Max-Age={8 * 3600}" in session
    assert "access" not in session  # a random id; the tokens never leave the process
    assert any(c.startswith(FLOW_COOKIE + '=""') for c in cookies)  # the flow cookie is gone
    assert account(client)["email"] == ALICE.email


def callback(client: TestClient, **params: str) -> str:
    reply = client.get("/auth/callback", params=params, follow_redirects=False)
    assert reply.status_code == 303
    return str(reply.headers["location"])


def test_a_callback_without_a_started_sign_in_fails(client: TestClient, fake: FakeSupabase) -> None:
    assert callback(client, code=fake.code_for(ALICE)) == "/?signin=failed"
    assert "exchange_code" not in fake.calls
    assert account(client) == {"signed_in": False, "email": None, "firms": [], "invitations": []}


def test_an_error_from_google_or_no_code_fails(client: TestClient, fake: FakeSupabase) -> None:
    client.get("/auth/login", follow_redirects=False)
    assert callback(client, error="access_denied", code="x") == "/?signin=failed"
    assert callback(client) == "/?signin=failed"
    assert "exchange_code" not in fake.calls


def test_a_flow_is_used_once(client: TestClient, fake: FakeSupabase) -> None:
    client.get("/auth/login", follow_redirects=False)
    flow = client.cookies[FLOW_COOKIE]
    assert callback(client, code="wrong-code") == "/?signin=failed"
    client.cookies.set(FLOW_COOKIE, flow, path="/auth/callback")  # a replayed flow cookie
    assert callback(client, code=fake.code_for(ALICE)) == "/?signin=failed"
    assert fake.calls.count("exchange_code") == 1


def test_an_expired_flow_fails(client: TestClient, fake: FakeSupabase, clock: Clock) -> None:
    client.get("/auth/login", follow_redirects=False)
    clock.advance(seconds=601)
    assert callback(client, code=fake.code_for(ALICE)) == "/?signin=failed"


@pytest.mark.parametrize(
    "user", [FakeUser("p@firm.test", provider="email"), FakeUser("u@firm.test", verified=False)]
)
def test_only_a_verified_google_email_is_accepted(
    client: TestClient, fake: FakeSupabase, user: FakeUser
) -> None:
    client.get("/auth/login", follow_redirects=False)
    assert callback(client, code=fake.code_for(user)) == "/?signin=refused"
    assert account(client)["signed_in"] is False


def test_supabase_down_during_sign_in_says_so(client: TestClient, fake: FakeSupabase) -> None:
    client.get("/auth/login", follow_redirects=False)
    fake.fail = SupabaseError("unavailable")
    assert callback(client, code=fake.code_for(ALICE)) == "/?signin=unavailable"


def test_unfinished_sign_ins_are_bounded(app_and_auth: tuple[Any, Auth], clock: Clock) -> None:
    _, auth = app_and_auth
    first, _ = auth.start_flow()
    for _ in range(MAX_FLOWS):
        auth.start_flow()
    assert len(auth._flows) == MAX_FLOWS
    assert first not in auth._flows  # the oldest went first
    clock.advance(seconds=601)
    auth.start_flow()
    assert len(auth._flows) == 1  # the stale ones were swept


# --- the token in front of every non-page route --------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/account"), ("POST", "/auth/logout"), ("POST", "/firms")]
)
def test_every_api_route_needs_the_per_run_token(
    app_and_auth: tuple[Any, Auth], method: str, path: str
) -> None:
    anonymous = TestClient(app_and_auth[0])
    assert anonymous.request(method, path).status_code == 401
    wrong = TestClient(app_and_auth[0], headers={TOKEN_HEADER: "guess"})
    assert wrong.request(method, path, json={"name": ""}).status_code == 401  # before the body


@pytest.mark.parametrize(("method", "path"), [("GET", "/account"), ("POST", "/auth/logout")])
def test_every_api_route_refuses_a_foreign_origin(
    client: TestClient, method: str, path: str
) -> None:
    reply = client.request(method, path, headers={"Origin": "http://evil.example"})
    assert reply.status_code == 403


# --- sessions -------------------------------------------------------------------------------


def test_a_session_ends_after_its_hours(
    client: TestClient, fake: FakeSupabase, clock: Clock
) -> None:
    sign_in(client, fake, ALICE)
    clock.advance(hours=8)
    assert account(client)["signed_in"] is False


def test_tokens_are_refreshed_before_they_expire(
    client: TestClient, fake: FakeSupabase, clock: Clock
) -> None:
    sign_in(client, fake, ALICE)
    clock.advance(minutes=59, seconds=1)  # within the minute before expiry
    assert account(client)["signed_in"] is True
    assert fake.calls.count("refresh") == 1
    assert len(fake.access) == 2  # the firm calls used the new access token


def test_a_refused_refresh_signs_the_user_out(
    client: TestClient, fake: FakeSupabase, clock: Clock
) -> None:
    sign_in(client, fake, ALICE)
    clock.advance(minutes=59, seconds=30)
    fake.fail = SupabaseError("unauthorized")
    assert account(client)["signed_in"] is False


def test_supabase_down_at_refresh_is_a_503_and_keeps_the_session(
    client: TestClient, fake: FakeSupabase, clock: Clock
) -> None:
    sign_in(client, fake, ALICE)
    clock.advance(minutes=59, seconds=30)
    fake.fail = SupabaseError("unavailable")
    reply = client.get("/account")
    assert reply.status_code == 503
    assert reply.json() == {"detail": "The sign-in service is unavailable. Try again shortly."}
    assert account(client)["signed_in"] is True


def test_a_rejected_token_at_a_firm_call_signs_the_user_out(
    client: TestClient, fake: FakeSupabase
) -> None:
    sign_in(client, fake, ALICE)
    fake.access.clear()  # Supabase no longer knows the access token
    assert client.post("/firms", json={"name": "Firm"}).status_code == 401
    assert account(client)["signed_in"] is False


def test_supabase_down_at_a_firm_call_is_a_503(client: TestClient, fake: FakeSupabase) -> None:
    sign_in(client, fake, ALICE)
    fake.fail = SupabaseError("unavailable")
    assert client.post("/firms", json={"name": "Firm"}).status_code == 503


def test_a_wrong_shape_from_my_firms_is_a_503(client: TestClient, fake: FakeSupabase) -> None:
    sign_in(client, fake, ALICE)
    fake._my_firms = lambda user: [{"id": "not-a-uuid"}]  # type: ignore[method-assign]
    assert client.get("/account").status_code == 503


def test_sign_out_ends_the_session_here_and_at_supabase(
    client: TestClient, fake: FakeSupabase
) -> None:
    sign_in(client, fake, ALICE)
    reply = client.post("/auth/logout")
    assert reply.status_code == 204
    assert any(c.startswith(SESSION_COOKIE + '=""') for c in set_cookies(reply))
    assert len(fake.signed_out) == 1
    assert account(client)["signed_in"] is False


def test_sign_out_works_when_supabase_does_not_answer(
    client: TestClient, fake: FakeSupabase
) -> None:
    sign_in(client, fake, ALICE)
    session = client.cookies[SESSION_COOKIE]
    fake.fail = SupabaseError("unavailable")
    assert client.post("/auth/logout").status_code == 204
    client.cookies.set(SESSION_COOKIE, session)  # the old cookie, presented again
    assert account(client)["signed_in"] is False


def test_sign_out_without_a_session_is_harmless(client: TestClient, fake: FakeSupabase) -> None:
    assert client.post("/auth/logout").status_code == 204
    assert fake.signed_out == []


def test_review_access_is_for_its_uploader_only(
    app_and_auth: tuple[Any, Auth], client: TestClient, fake: FakeSupabase
) -> None:
    _, auth = app_and_auth
    sign_in(client, fake, ALICE)
    firm = client.post("/firms", json={"name": "Firm"}).json()["id"]
    request: Any = type("R", (), {"cookies": dict(client.cookies)})()
    ReviewAccess(auth, UUID(firm), ALICE.user_id).check(request)  # the uploader: allowed
    with pytest.raises(HTTPException) as caught:
        ReviewAccess(auth, UUID(firm), uuid4()).check(request)
    assert caught.value.status_code == 403
    assert caught.value.detail == "This review was opened by another user."
    with pytest.raises(HTTPException) as caught:
        ReviewAccess(auth, uuid4(), ALICE.user_id).check(request)
    assert caught.value.detail == "You are not a member of this firm."


def test_membership_is_cached_for_a_minute(
    app_and_auth: tuple[Any, Auth], client: TestClient, fake: FakeSupabase, clock: Clock
) -> None:
    _, auth = app_and_auth
    sign_in(client, fake, ALICE)
    request: Any = type("R", (), {"cookies": dict(client.cookies)})()
    auth.firms(request)
    auth.firms(request)
    assert fake.calls.count("my_firms") == 1
    clock.advance(seconds=60)
    auth.firms(request)
    assert fake.calls.count("my_firms") == 2
    auth.forget_firms()
    auth.firms(request)
    assert fake.calls.count("my_firms") == 3
    assert auth.firms(request, fresh=True) == ()
    assert fake.calls.count("my_firms") == 4
