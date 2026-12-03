"""The Supabase wire: Google sign-in with PKCE and the firm functions (ADR 0009).

Standard library only, like ``mapping/local_client.py``: no SDK, no JWT library. The server
exchanges the sign-in code for tokens in a direct HTTPS call to Supabase, so the answer comes
from the issuer itself and its signature does not need checking here. Every firm action is a
database function (``supabase/firms.sql``) called with the user's own token, so the database
decides what that user may do.

Errors carry our own fixed wording, never Supabase's text, a token or an email: a function's
refusal is one of ``REASONS``; anything else is ``unavailable`` or ``unauthorized``. Nothing
here logs.
"""

import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

REASONS = frozenset({"not_allowed", "not_found", "invalid", "exists", "limit"})
"""The refusals ``supabase/firms.sql`` raises, each as its whole message."""

_UNAUTHORIZED = frozenset({401, 403})
_SERVER_ERROR = 500
_MAX_REPLY_BYTES = 1_000_000


def _http_only_opener() -> urllib.request.OpenerDirector:
    """http and https only, and no redirect is followed (as in ``local_client``)."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.UnknownHandler(),
    ):
        opener.add_handler(handler)
    return opener


_HTTP_ONLY = _http_only_opener()

ErrorKind = Literal["unavailable", "unauthorized", "refused"]


class SupabaseError(Exception):
    """A failed call. ``refused`` carries one of ``REASONS``; the message is always ours."""

    def __init__(self, kind: ErrorKind, reason: str | None = None) -> None:
        super().__init__(kind if reason is None else f"{kind}: {reason}")
        self.kind = kind
        self.reason = reason


@dataclass(frozen=True, repr=False)  # holds an email: never printed in a traceback or a log
class Tokens:
    """What a sign-in or a refresh returns: the user and their tokens (never logged)."""

    access: SecretStr
    refresh: SecretStr
    expires_at: datetime
    user_id: UUID
    email: str
    provider: str
    email_verified: bool


class _AppMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    provider: str = ""


class _UserMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    email_verified: bool = False


class _User(BaseModel):
    """The part of Supabase's user we read; the rest of its reply is ignored, not forbidden."""

    model_config = ConfigDict(extra="ignore", frozen=True)
    id: UUID
    email: str = Field(min_length=3, max_length=254)
    email_confirmed_at: datetime | None = None
    app_metadata: _AppMetadata = _AppMetadata()
    user_metadata: _UserMetadata = _UserMetadata()


class _TokenReply(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    access_token: str = Field(min_length=1)
    refresh_token: str = Field(min_length=1)
    expires_in: int = Field(gt=0)
    user: _User


def pkce_pair() -> tuple[str, str]:
    """A fresh ``(verifier, challenge)``: the challenge is the verifier's SHA-256, base64url."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class SupabaseClient:
    """One Supabase project, reached with its public anon key."""

    url: str
    anon_key: SecretStr
    timeout_seconds: float = 10.0
    clock: Callable[[], datetime] = _now

    def authorize_url(self, redirect_to: str, challenge: str) -> str:
        """Where the browser goes to sign in with Google; Supabase returns it with ``?code=``."""
        query = urllib.parse.urlencode(
            {
                "provider": "google",
                "redirect_to": redirect_to,
                "code_challenge": challenge,
                "code_challenge_method": "s256",
            }
        )
        return f"{self.url}/auth/v1/authorize?{query}"

    def exchange_code(self, code: str, verifier: str) -> Tokens:
        """Swap the one-time sign-in code for the user and their tokens."""
        reply = self._call(
            "/auth/v1/token?grant_type=pkce", {"auth_code": code, "code_verifier": verifier}
        )
        return self._tokens(reply)

    def refresh(self, refresh_token: SecretStr) -> Tokens:
        """New tokens before the old access token expires."""
        reply = self._call(
            "/auth/v1/token?grant_type=refresh_token",
            {"refresh_token": refresh_token.get_secret_value()},
        )
        return self._tokens(reply)

    def sign_out(self, access_token: SecretStr) -> None:
        """Revoke this session's refresh token at Supabase."""
        self._call("/auth/v1/logout?scope=local", {}, access_token)

    def rpc(self, access_token: SecretStr, name: str, args: Mapping[str, str]) -> Any:
        """Call one of the firm functions as the signed-in user."""
        return self._call(f"/rest/v1/rpc/{urllib.parse.quote(name)}", dict(args), access_token)

    def _tokens(self, reply: Any) -> Tokens:
        try:
            parsed = _TokenReply.model_validate(reply)
        except ValidationError:
            # Its message would echo the reply, tokens included: say nothing of it.
            raise SupabaseError("unavailable") from None
        user = parsed.user
        return Tokens(
            access=SecretStr(parsed.access_token),
            refresh=SecretStr(parsed.refresh_token),
            expires_at=self.clock() + timedelta(seconds=parsed.expires_in),
            user_id=user.id,
            email=user.email.strip().lower(),
            provider=user.app_metadata.provider,
            email_verified=user.user_metadata.email_verified or user.email_confirmed_at is not None,
        )

    def _call(self, path: str, body: Mapping[str, Any], token: SecretStr | None = None) -> Any:
        headers = {
            "apikey": self.anon_key.get_secret_value(),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if token is not None:
            headers["Authorization"] = "Bearer " + token.get_secret_value()
        request = urllib.request.Request(  # noqa: S310 (the opener knows http and https only)
            self.url + path, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with _HTTP_ONLY.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(_MAX_REPLY_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise _http_error(exc, auth_endpoint=path.startswith("/auth/")) from None
        except (urllib.error.URLError, OSError):
            raise SupabaseError("unavailable") from None
        if len(raw) > _MAX_REPLY_BYTES:
            raise SupabaseError("unavailable")
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except ValueError:
            raise SupabaseError("unavailable") from None


def _http_error(exc: urllib.error.HTTPError, *, auth_endpoint: bool) -> SupabaseError:
    """A function's refusal by its fixed word; a rejected code or token; anything else.

    On ``/auth/v1`` every 4xx means the code or the refresh token was refused. On the
    database API only 401 and 403 do; a 404 there means ``firms.sql`` was not run, which is
    the service being unavailable, not the user being signed out.
    """
    if exc.code >= _SERVER_ERROR:
        return SupabaseError("unavailable")
    try:
        body = json.loads(exc.read(_MAX_REPLY_BYTES))
    except (ValueError, OSError):
        body = None
    if isinstance(body, dict) and body.get("code") == "P0001" and body.get("message") in REASONS:
        return SupabaseError("refused", str(body["message"]))
    if auth_endpoint or exc.code in _UNAUTHORIZED:
        return SupabaseError("unauthorized")
    return SupabaseError("unavailable")
