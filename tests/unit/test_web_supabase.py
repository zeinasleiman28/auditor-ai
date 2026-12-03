"""The Supabase wire: exact requests, the reply parsed to our shape, and errors in our words."""

import base64
import hashlib
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr

from auditor_ai.web import supabase as supabase_module
from auditor_ai.web.supabase import SupabaseClient, SupabaseError, pkce_pair

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
USER_ID = "8f1d7c1e-3c55-4c1a-9c55-2f8a2e0b6b11"
KEY = SecretStr("anon-key")


def token_reply(**user: Any) -> dict[str, Any]:
    return {
        "access_token": "access-1",
        "refresh_token": "refresh-1",
        "expires_in": 3600,
        "token_type": "bearer",
        "user": {
            "id": USER_ID,
            "email": " Alice@Firm.TEST ",
            "app_metadata": {"provider": "google", "providers": ["google"]},
            "user_metadata": {"email_verified": True, "full_name": "Synthetic"},
            **user,
        },
    }


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self, limit: int = -1) -> bytes:
        return self.body if limit < 0 else self.body[:limit]

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        pass


def wire(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[urllib.request.Request]:
    """Replace the opener; every request is recorded, ``outcome`` is the answer or the error."""
    calls: list[urllib.request.Request] = []

    class FakeOpener:
        def open(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
            assert timeout == 10.0
            calls.append(request)
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, bytes):
                return FakeResponse(outcome)
            return FakeResponse(json.dumps(outcome).encode("utf-8"))

    monkeypatch.setattr(supabase_module, "_HTTP_ONLY", FakeOpener())
    return calls


def http_error(status: int, body: Any = b"") -> urllib.error.HTTPError:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return urllib.error.HTTPError(
        "https://project.supabase.test", status, "error", None, io.BytesIO(raw)
    )


def client() -> SupabaseClient:
    return SupabaseClient("https://project.supabase.test", KEY, clock=lambda: NOW)


def body_of(request: urllib.request.Request) -> Any:
    assert isinstance(request.data, bytes)
    return json.loads(request.data)


# --- sign-in --------------------------------------------------------------------------------


def test_the_pkce_challenge_is_the_verifiers_sha256() -> None:
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128  # RFC 7636
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert pkce_pair()[0] != verifier


def test_the_authorize_url_asks_for_google_with_the_challenge() -> None:
    url = client().authorize_url("http://127.0.0.1:8765/auth/callback", "CHALLENGE")
    parts = urllib.parse.urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://project.supabase.test/auth/v1/authorize"
    )
    assert dict(urllib.parse.parse_qsl(parts.query)) == {
        "provider": "google",
        "redirect_to": "http://127.0.0.1:8765/auth/callback",
        "code_challenge": "CHALLENGE",
        "code_challenge_method": "s256",
    }


def test_the_code_exchange_posts_code_and_verifier_with_the_anon_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = wire(monkeypatch, token_reply())
    tokens = client().exchange_code("CODE", "VERIFIER")
    (request,) = calls
    assert request.full_url == "https://project.supabase.test/auth/v1/token?grant_type=pkce"
    assert request.get_method() == "POST"
    assert request.get_header("Apikey") == "anon-key"
    assert request.get_header("Authorization") is None
    assert body_of(request) == {"auth_code": "CODE", "code_verifier": "VERIFIER"}
    assert tokens.access.get_secret_value() == "access-1"
    assert tokens.refresh.get_secret_value() == "refresh-1"
    assert tokens.expires_at == NOW + timedelta(hours=1)
    assert tokens.user_id == UUID(USER_ID)
    assert tokens.email == "alice@firm.test"  # trimmed, lower-cased
    assert tokens.provider == "google"
    assert tokens.email_verified


def test_a_confirmed_email_counts_as_verified_without_the_metadata_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire(monkeypatch, token_reply(user_metadata={}, email_confirmed_at="2026-12-01T10:00:00Z"))
    assert client().exchange_code("CODE", "V").email_verified
    wire(monkeypatch, token_reply(user_metadata={}, app_metadata={"provider": "email"}))
    tokens = client().exchange_code("CODE", "V")
    assert not tokens.email_verified
    assert tokens.provider == "email"


def test_the_tokens_repr_shows_no_email_and_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    wire(monkeypatch, token_reply())
    text = repr(client().exchange_code("CODE", "V"))
    assert "alice" not in text
    assert "access-1" not in text


def test_refresh_posts_the_refresh_token(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = wire(monkeypatch, token_reply())
    client().refresh(SecretStr("refresh-0"))
    assert calls[0].full_url.endswith("/auth/v1/token?grant_type=refresh_token")
    assert body_of(calls[0]) == {"refresh_token": "refresh-0"}


def test_sign_out_revokes_this_session_only(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = wire(monkeypatch, b"")
    client().sign_out(SecretStr("access-1"))
    assert calls[0].full_url == "https://project.supabase.test/auth/v1/logout?scope=local"
    assert calls[0].get_header("Authorization") == "Bearer access-1"


# --- the firm functions --------------------------------------------------------------------


def test_rpc_calls_the_function_as_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = wire(monkeypatch, [{"id": USER_ID, "name": "Firm", "role": "owner"}])
    reply = client().rpc(SecretStr("access-1"), "my_firms", {})
    assert reply == [{"id": USER_ID, "name": "Firm", "role": "owner"}]
    (request,) = calls
    assert request.full_url == "https://project.supabase.test/rest/v1/rpc/my_firms"
    assert request.get_header("Authorization") == "Bearer access-1"
    assert request.get_header("Apikey") == "anon-key"
    assert body_of(request) == {}


def test_rpc_sends_the_arguments_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = wire(monkeypatch, b"   ")
    args = {"target_firm": USER_ID, "invitee_email": "b@firm.test"}
    assert client().rpc(SecretStr("a"), "invite", args) is None  # an empty reply is None
    assert body_of(calls[0]) == args


# --- errors ---------------------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["not_allowed", "not_found", "invalid", "exists", "limit"])
def test_a_function_refusal_keeps_only_its_fixed_word(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    body = {"code": "P0001", "message": reason, "details": None, "hint": None}
    wire(monkeypatch, http_error(400, body))
    with pytest.raises(SupabaseError) as caught:
        client().rpc(SecretStr("a"), "invite", {})
    assert (caught.value.kind, caught.value.reason) == ("refused", reason)


@pytest.mark.parametrize(
    ("path", "error", "kind"),
    [
        ("rpc", http_error(400, {"code": "P0001", "message": "drop table firms"}), "unavailable"),
        ("rpc", http_error(400, {"code": "22P02", "message": "invalid input"}), "unavailable"),
        ("rpc", http_error(404, {"code": "PGRST202"}), "unavailable"),  # firms.sql not run
        ("rpc", http_error(401, {"code": "PGRST301", "message": "JWT expired"}), "unauthorized"),
        ("rpc", http_error(403, b"not json"), "unauthorized"),
        ("rpc", http_error(503), "unavailable"),
        ("token", http_error(400, {"error": "invalid_grant"}), "unauthorized"),
        ("token", http_error(404, {"error_code": "flow_state_not_found"}), "unauthorized"),
        ("token", http_error(500), "unavailable"),
        ("token", urllib.error.URLError("no route"), "unavailable"),
        ("token", TimeoutError(), "unavailable"),
        ("token", b"<html>not json</html>", "unavailable"),
        pytest.param("token", b"x" * 1_000_001, "unavailable", id="oversized-reply"),
    ],
)
def test_every_other_failure_is_a_kind_in_our_words(
    monkeypatch: pytest.MonkeyPatch, path: str, error: Any, kind: str
) -> None:
    wire(monkeypatch, error)
    calls = {
        "rpc": lambda: client().rpc(SecretStr("a"), "my_firms", {}),
        "token": lambda: client().exchange_code("CODE", "V"),
    }
    with pytest.raises(SupabaseError) as caught:
        calls[path]()
    assert caught.value.kind == kind
    assert caught.value.reason is None
    assert caught.value.__cause__ is None  # no chained text from Supabase in a traceback
    assert caught.value.__context__ is None or caught.value.__suppress_context__


def test_a_malformed_token_reply_says_nothing_of_its_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = token_reply()
    reply["expires_in"] = "soon"
    wire(monkeypatch, reply)
    with pytest.raises(SupabaseError) as caught:
        client().exchange_code("CODE", "V")
    assert str(caught.value) == "unavailable"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
