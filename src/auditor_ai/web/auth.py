"""Google sign-in through Supabase, the sessions it creates, and who may open what (ADR 0009).

Off unless ``AUDITOR_AI_AUTH_PROVIDER=supabase``. Then the workbook app serves:

* ``GET /auth/login``: a PKCE pair whose verifier stays in this process, tied to this browser
  by a ten-minute cookie, then a redirect to Supabase and Google.
* ``GET /auth/callback``: the one-time code is swapped for the user; only a verified Google
  email is accepted. The session cookie is random, ``HttpOnly`` and ``SameSite=Strict``; the
  user's Supabase tokens stay in this process's memory and never reach the browser.
* ``POST /auth/logout``: behind the per-run token and the origin check, like every route that
  is not a page or a redirect.

Sessions, and the firms each user belongs to, live in memory: a restart signs everyone out.
Membership is re-read from Supabase at most every ``MEMBERSHIP_SECONDS``, and at once after a
change made through this process. Nothing here logs, and every error text is fixed.
"""

import contextlib
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, NoReturn
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, SecretStr, TypeAdapter, ValidationError

from auditor_ai.config import Settings
from auditor_ai.netguard import host_kind
from auditor_ai.web.app import SECURITY_HEADERS, TOKEN_HEADER
from auditor_ai.web.supabase import SupabaseClient, SupabaseError, Tokens, pkce_pair

SESSION_COOKIE = "auditor_ai_session"
FLOW_COOKIE = "auditor_ai_login"
FLOW_SECONDS = 600
MAX_FLOWS = 100
"""Sign-ins started and not finished; the oldest is dropped beyond this."""
MEMBERSHIP_SECONDS = 60
REFRESH_MARGIN = timedelta(seconds=60)
UNAVAILABLE = "The sign-in service is unavailable. Try again shortly."
SIGNED_OUT = "Sign in again to continue."
NOT_A_MEMBER = "You are not a member of this firm."
NOT_YOURS = "This review was opened by another user."


class AuthConfigError(ValueError):
    """Sign-in is on but cannot work: the app refuses to start rather than run without it."""


@dataclass(frozen=True)
class AuthConfig:
    url: str
    anon_key: SecretStr
    session_hours: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "AuthConfig | None":
        """None when sign-in is off; an error when it is on and half configured."""
        if settings.auth_provider == "none":
            return None
        url = (settings.supabase_url or "").strip().rstrip("/")
        parts = urlsplit(url)
        kind = host_kind(url)
        if (
            kind == "invalid"
            or (parts.scheme != "https" and kind != "loopback")
            or parts.path
            or parts.query
            or parts.fragment
            or parts.username is not None
        ):
            raise AuthConfigError(
                "AUDITOR_AI_SUPABASE_URL must be the project URL, https://<ref>.supabase.co "
                "(http:// only on this machine)"
            )
        key = settings.supabase_anon_key
        if key is None or not key.get_secret_value().strip():
            raise AuthConfigError("AUDITOR_AI_SUPABASE_ANON_KEY is missing")
        return cls(url, key, settings.auth_session_hours)


class Firm(BaseModel):
    """One audit firm the user belongs to, as ``my_firms()`` returns it."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: UUID
    name: str
    role: Literal["owner", "member"]


_FIRMS = TypeAdapter(tuple[Firm, ...])


@dataclass(repr=False)  # holds an email: never printed in a traceback or a log
class UserSession:
    tokens: Tokens
    ends_at: datetime
    firms: tuple[Firm, ...] | None = None
    firms_read_at: datetime | None = None

    @property
    def user_id(self) -> UUID:
        return self.tokens.user_id

    @property
    def email(self) -> str:
        return self.tokens.email


class SignInError(Exception):
    """Why a sign-in did not finish; the page shows a fixed message per reason."""

    def __init__(self, reason: Literal["failed", "refused", "unavailable"]) -> None:
        super().__init__(reason)
        self.reason = reason


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Auth:
    """Sign-ins in progress, signed-in users and their firms, for one process."""

    client: SupabaseClient
    session_hours: int
    callback_url: str
    clock: Callable[[], datetime] = _now
    _sessions: dict[str, UserSession] = field(default_factory=dict, init=False, repr=False)
    _flows: dict[str, tuple[str, datetime]] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @classmethod
    def from_config(cls, config: AuthConfig, callback_url: str) -> "Auth":
        return cls(SupabaseClient(config.url, config.anon_key), config.session_hours, callback_url)

    def start_flow(self) -> tuple[str, str]:
        """A new sign-in: ``(flow id for the cookie, Supabase URL to redirect to)``."""
        verifier, challenge = pkce_pair()
        flow_id = secrets.token_urlsafe(32)
        now = self.clock()
        with self._lock:
            for stale in [key for key, (_, until) in self._flows.items() if until <= now]:
                del self._flows[stale]
            while len(self._flows) >= MAX_FLOWS:
                del self._flows[next(iter(self._flows))]
            self._flows[flow_id] = (verifier, now + timedelta(seconds=FLOW_SECONDS))
        return flow_id, self.client.authorize_url(self.callback_url, challenge)

    def finish_flow(self, flow_id: str, code: str) -> str:
        """The new session's id. A flow is used once, so a replayed code finds nothing."""
        with self._lock:
            flow = self._flows.pop(flow_id, None)
        if flow is None or flow[1] <= self.clock():
            raise SignInError("failed")
        try:
            tokens = self.client.exchange_code(code, flow[0])
        except SupabaseError as exc:
            raise SignInError("unavailable" if exc.kind == "unavailable" else "failed") from None
        if tokens.provider != "google" or not tokens.email_verified:
            raise SignInError("refused")
        session_id = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[session_id] = UserSession(
                tokens, self.clock() + timedelta(hours=self.session_hours)
            )
        return session_id

    def user(self, request: Request) -> UserSession:
        """This request's signed-in user, with tokens valid for a while yet; 401 otherwise."""
        return self._session(request)[1]

    def call(self, request: Request, name: str, args: Mapping[str, str]) -> Any:
        """A firm function as this request's user. Only a refusal stays a ``SupabaseError``."""
        session_id, session = self._session(request)
        try:
            return self.client.rpc(session.tokens.access, name, args)
        except SupabaseError as exc:
            if exc.kind == "refused":
                raise
            self._fail(session_id, exc)

    def firms(self, request: Request, *, fresh: bool = False) -> tuple[Firm, ...]:
        """The user's firms, read again when older than ``MEMBERSHIP_SECONDS`` or on request."""
        session = self.user(request)
        now = self.clock()
        cached, read_at = session.firms, session.firms_read_at
        recent = read_at is not None and now - read_at < timedelta(seconds=MEMBERSHIP_SECONDS)
        if not fresh and cached is not None and recent:
            return cached
        try:
            firms = _FIRMS.validate_python(self.call(request, "my_firms", {}))
        except (SupabaseError, ValidationError):
            raise HTTPException(503, UNAVAILABLE) from None
        with self._lock:
            session.firms, session.firms_read_at = firms, now
        return firms

    def forget_firms(self) -> None:
        """After a membership change: every user re-reads their firms on the next request."""
        with self._lock:
            for session in self._sessions.values():
                session.firms = None

    def require_member(
        self, request: Request, firm_id: UUID, *, user_id: UUID | None = None
    ) -> tuple[UserSession, Firm]:
        """The user and the firm, if the user is (still) a member; 401 or 403 otherwise."""
        session = self.user(request)
        if user_id is not None and session.user_id != user_id:
            raise HTTPException(403, NOT_YOURS)
        firm = next((f for f in self.firms(request) if f.id == firm_id), None)
        if firm is None:
            raise HTTPException(403, NOT_A_MEMBER)
        return session, firm

    def end(self, request: Request) -> None:
        """Sign out here, and revoke the session at Supabase if it answers."""
        with self._lock:
            session = self._sessions.pop(request.cookies.get(SESSION_COOKIE, ""), None)
        if session is not None:
            # Signed out here already; if Supabase does not answer, its copy expires on its own.
            with contextlib.suppress(SupabaseError):
                self.client.sign_out(session.tokens.access)

    def _session(self, request: Request) -> tuple[str, UserSession]:
        session_id = request.cookies.get(SESSION_COOKIE, "")
        now = self.clock()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None and session.ends_at <= now:
                del self._sessions[session_id]
                session = None
        if session is None:
            raise HTTPException(401, SIGNED_OUT)
        if session.tokens.expires_at - REFRESH_MARGIN <= now:
            try:
                tokens = self.client.refresh(session.tokens.refresh)
            except SupabaseError as exc:
                self._fail(session_id, exc)
            with self._lock:
                session.tokens = tokens
        return session_id, session

    def _fail(self, session_id: str, exc: SupabaseError) -> NoReturn:
        """A rejected token signs the user out (401); anything else is a 503 to retry."""
        if exc.kind == "unauthorized":
            with self._lock:
                self._sessions.pop(session_id, None)
            raise HTTPException(401, SIGNED_OUT) from None
        raise HTTPException(503, UNAVAILABLE) from None


@dataclass(frozen=True)
class ReviewAccess:
    """Who may use one uploaded review: the user who opened it, while a member of its firm."""

    auth: Auth
    firm_id: UUID
    user_id: UUID

    def check(self, request: Request) -> None:
        self.auth.require_member(request, self.firm_id, user_id=self.user_id)


def check_caller(request: Request, token: str) -> None:
    """The per-run token and the origin, checked as ``app.guard`` checks them."""
    given = request.headers.get(TOKEN_HEADER, "")
    if not secrets.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
        raise HTTPException(401, "Reopen the address printed in the terminal.")
    origin = request.headers.get("origin")
    if origin is not None and origin != "http://" + request.headers.get("host", ""):
        raise HTTPException(403, "forbidden origin")


def guarded_router(token: str) -> APIRouter:
    """A router whose every route checks the token and origin before anything else."""

    def guard(request: Request) -> None:
        check_caller(request, token)

    return APIRouter(dependencies=[Depends(guard)])


def add_auth_routes(app: FastAPI, auth: Auth, token: str) -> None:
    @app.get("/auth/login")
    def login() -> Response:
        flow_id, url = auth.start_flow()
        response = RedirectResponse(url, status_code=303, headers=SECURITY_HEADERS)
        response.set_cookie(
            FLOW_COOKIE,
            flow_id,
            max_age=FLOW_SECONDS,
            path="/auth/callback",
            httponly=True,
            samesite="lax",  # Supabase's redirect back here is a cross-site navigation
        )
        return response

    @app.get("/auth/callback")
    def callback(
        request: Request,
        code: Annotated[str, Query(max_length=512)] = "",
        error: Annotated[str, Query(max_length=512)] = "",
    ) -> Response:
        flow_id = request.cookies.get(FLOW_COOKIE, "")
        session_id, outcome = None, "failed"
        if code and flow_id and not error:
            try:
                session_id = auth.finish_flow(flow_id, code)
            except SignInError as exc:
                outcome = exc.reason
        target = "/" if session_id else f"/?signin={outcome}"
        response = RedirectResponse(target, status_code=303, headers=SECURITY_HEADERS)
        response.delete_cookie(FLOW_COOKIE, path="/auth/callback", httponly=True, samesite="lax")
        if session_id:
            response.set_cookie(
                SESSION_COOKIE,
                session_id,
                max_age=auth.session_hours * 3600,
                path="/",
                httponly=True,
                samesite="strict",
            )
        return response

    router = guarded_router(token)

    @router.post("/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        auth.end(request)
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
        return response

    app.include_router(router)
