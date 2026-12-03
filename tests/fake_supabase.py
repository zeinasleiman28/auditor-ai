"""A Supabase stand-in for the sign-in and firm tests, with the rules of ``supabase/firms.sql``.

It answers like ``SupabaseClient``: tokens for a sign-in code, the firm functions' JSON, and
each refusal as ``SupabaseError("refused", word)``. Users and firms are synthetic.
"""

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from auditor_ai.web.app import TOKEN_HEADER
from auditor_ai.web.auth import Auth
from auditor_ai.web.supabase import SupabaseError, Tokens
from auditor_ai.web.upload import upload_app

TOKEN = "upload-token"  # noqa: S105 (a test token, not a secret)
SUPABASE = "https://project.supabase.test"


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass(frozen=True)
class FakeUser:
    email: str
    user_id: UUID = field(default_factory=uuid4)
    provider: str = "google"
    verified: bool = True


ALICE = FakeUser("alice@firm.test")
BILAL = FakeUser("bilal@firm.test")
CARLA = FakeUser("carla@elsewhere.test")


class FakeSupabase:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.expires_in = 3600
        self.fail: SupabaseError | None = None
        """Raised by the next call of any kind, then cleared."""
        self.calls: list[str] = []
        self.challenges: list[str] = []
        self.signed_out: list[str] = []
        self.codes: dict[str, FakeUser] = {}
        self.access: dict[str, FakeUser] = {}
        self.refresh_tokens: dict[str, FakeUser] = {}
        self.firms: dict[UUID, tuple[str, UUID]] = {}
        self.members: dict[tuple[UUID, UUID], tuple[str, str]] = {}
        self.invitations: dict[UUID, tuple[UUID, str]] = {}

    # --- the sign-in half ---

    def code_for(self, user: FakeUser) -> str:
        """What Google and Supabase would put in ``/auth/callback?code=`` for this user."""
        code = secrets.token_hex(8)
        self.codes[code] = user
        return code

    def authorize_url(self, redirect_to: str, challenge: str) -> str:
        self.challenges.append(challenge)
        return f"{SUPABASE}/auth/v1/authorize?redirect_to={redirect_to}"

    def exchange_code(self, code: str, verifier: str) -> Tokens:
        self._maybe_fail("exchange_code")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        user = self.codes.pop(code, None)
        if user is None or challenge not in self.challenges:
            raise SupabaseError("unauthorized")
        return self._issue(user)

    def refresh(self, refresh_token: SecretStr) -> Tokens:
        self._maybe_fail("refresh")
        user = self.refresh_tokens.pop(refresh_token.get_secret_value(), None)
        if user is None:
            raise SupabaseError("unauthorized")
        return self._issue(user)

    def sign_out(self, access_token: SecretStr) -> None:
        self._maybe_fail("sign_out")
        self.signed_out.append(access_token.get_secret_value())

    def _issue(self, user: FakeUser) -> Tokens:
        access, refresh = secrets.token_hex(8), secrets.token_hex(8)
        self.access[access] = user
        self.refresh_tokens[refresh] = user
        return Tokens(
            access=SecretStr(access),
            refresh=SecretStr(refresh),
            expires_at=self.clock() + timedelta(seconds=self.expires_in),
            user_id=user.user_id,
            email=user.email,
            provider=user.provider,
            email_verified=user.verified,
        )

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if self.fail is not None:
            fail, self.fail = self.fail, None
            raise fail

    # --- the firm functions ---

    def rpc(self, access_token: SecretStr, name: str, args: dict[str, str]) -> Any:
        self._maybe_fail(name)
        user = self.access.get(access_token.get_secret_value())
        if user is None:
            raise SupabaseError("unauthorized")
        return getattr(self, "_" + name)(user, **args)

    @staticmethod
    def _refuse(reason: str) -> SupabaseError:
        return SupabaseError("refused", reason)

    def _require_owner(self, user: FakeUser, firm: UUID) -> None:
        member = self.members.get((firm, user.user_id))
        if member is None:
            raise self._refuse("not_found")
        if member[1] != "owner":
            raise self._refuse("not_allowed")

    def _owner_email(self, firm: UUID) -> str:
        return next(
            e for (f, _), (e, role) in self.members.items() if f == firm and role == "owner"
        )

    def _create_firm(self, user: FakeUser, firm_name: str) -> str:
        if sum(owner == user.user_id for _, owner in self.firms.values()) >= 20:
            raise self._refuse("limit")
        firm = uuid4()
        self.firms[firm] = (firm_name, user.user_id)
        self.members[(firm, user.user_id)] = (user.email, "owner")
        return str(firm)

    def _my_firms(self, user: FakeUser) -> list[dict[str, str]]:
        return sorted(
            (
                {"id": str(firm), "name": self.firms[firm][0], "role": role}
                for (firm, uid), (_, role) in self.members.items()
                if uid == user.user_id
            ),
            key=lambda f: (f["name"], f["id"]),
        )

    def _my_invitations(self, user: FakeUser) -> list[dict[str, str]]:
        return [
            {"id": str(i), "firm_name": self.firms[firm][0], "invited_by": self._owner_email(firm)}
            for i, (firm, email) in self.invitations.items()
            if email == user.email
        ]

    def _firm_roster(self, user: FakeUser, target_firm: str) -> dict[str, Any]:
        firm = UUID(target_firm)
        self._require_owner(user, firm)
        return {
            "members": [
                {"user_id": str(uid), "email": email, "role": role}
                for (f, uid), (email, role) in self.members.items()
                if f == firm
            ],
            "invitations": [
                {"id": str(i), "email": email}
                for i, (f, email) in self.invitations.items()
                if f == firm
            ],
        }

    def _invite(self, user: FakeUser, target_firm: str, invitee_email: str) -> str:
        firm = UUID(target_firm)
        self._require_owner(user, firm)
        taken = {e for (f, _), (e, _) in self.members.items() if f == firm}
        taken |= {e for f, e in self.invitations.values() if f == firm}
        if invitee_email in taken:
            raise self._refuse("exists")
        invitation = uuid4()
        self.invitations[invitation] = (firm, invitee_email)
        return str(invitation)

    def _revoke_invitation(self, user: FakeUser, target_firm: str, invitation: str) -> None:
        firm = UUID(target_firm)
        self._require_owner(user, firm)
        found = self.invitations.get(UUID(invitation))
        if found is None or found[0] != firm:
            raise self._refuse("not_found")
        del self.invitations[UUID(invitation)]

    def _accept_invitation(self, user: FakeUser, invitation: str) -> str:
        found = self.invitations.get(UUID(invitation))
        if found is None or found[1] != user.email:
            raise self._refuse("not_found")
        del self.invitations[UUID(invitation)]
        self.members.setdefault((found[0], user.user_id), (user.email, "member"))
        return str(found[0])

    def _decline_invitation(self, user: FakeUser, invitation: str) -> None:
        found = self.invitations.get(UUID(invitation))
        if found is None or found[1] != user.email:
            raise self._refuse("not_found")
        del self.invitations[UUID(invitation)]

    def _remove_member(self, user: FakeUser, target_firm: str, member: str) -> None:
        firm = UUID(target_firm)
        self._require_owner(user, firm)
        key = (firm, UUID(member))
        if key not in self.members or self.members[key][1] == "owner":
            raise self._refuse("not_found")
        del self.members[key]


def auth_app(fake: FakeSupabase, clock: Clock) -> tuple[FastAPI, Auth]:
    auth = Auth(fake, 8, "http://testserver/auth/callback", clock)  # duck-typed SupabaseClient
    return upload_app(TOKEN, auth), auth


def browser(app: FastAPI) -> TestClient:
    """One person's browser: its own cookie jar, and the per-run token on every request."""
    return TestClient(app, headers={TOKEN_HEADER: TOKEN})


def sign_in(client: TestClient, fake: FakeSupabase, user: FakeUser) -> None:
    """The whole round trip: login, (Google), callback with a fresh code."""
    login = client.get("/auth/login", follow_redirects=False)
    assert login.status_code == 303, login.text
    reply = client.get(
        "/auth/callback", params={"code": fake.code_for(user)}, follow_redirects=False
    )
    assert reply.status_code == 303
    assert reply.headers["location"] == "/", reply.headers["location"]


def create_firm(client: TestClient, name: str = "Synthetic Audit SAL") -> str:
    reply = client.post("/firms", json={"name": name})
    assert reply.status_code == 200, reply.text
    return str(reply.json()["id"])
