"""The audit firms a signed-in user belongs to, and how owners manage them (ADR 0009).

Every route sits behind the per-run token, the origin check and a sign-in, and calls one
function of ``supabase/firms.sql`` as the user, so the database decides who may do what. This
module checks the input first, and turns each refusal into a fixed message.
"""

import re
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, TypeAdapter, ValidationError

from auditor_ai.domain.text import normalize_label
from auditor_ai.web.auth import UNAVAILABLE, Auth, Firm, guarded_router
from auditor_ai.web.supabase import SupabaseError

MAX_FIRM_NAME = 100
MAX_EMAIL = 254
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

REFUSALS: dict[str, tuple[int, str]] = {
    "not_allowed": (403, "Only the firm's owner can do that."),
    "not_found": (404, "Not found. It may have been removed or already used."),
    "invalid": (422, "Check the name or the email address and try again."),
    "exists": (409, "That person is already a member or already invited."),
    "limit": (409, "Limit reached: 20 firms per owner and 100 pending invitations per firm."),
}
"""Each refusal word of ``firms.sql``, as the page shows it."""


def _firm_name(value: str) -> str:
    name = normalize_label(value)
    if not 1 <= len(name) <= MAX_FIRM_NAME:
        raise ValueError(f"a firm name has 1 to {MAX_FIRM_NAME} characters")
    return name


def _email(value: str) -> str:
    email = normalize_label(value).lower()
    if len(email) > MAX_EMAIL or not _EMAIL.fullmatch(email):
        raise ValueError("enter an email address such as name@example.com")
    return email


FirmName = Annotated[str, AfterValidator(_firm_name)]
Email = Annotated[str, AfterValidator(_email)]


class CreateFirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: FirmName


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email


class CreatedOut(BaseModel):
    id: UUID


class InvitationOut(BaseModel):
    """An invitation waiting for the signed-in user."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: UUID
    firm_name: str
    invited_by: str


class MemberOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    user_id: UUID
    email: str
    role: Literal["owner", "member"]


class PendingOut(BaseModel):
    """An invitation the firm's owner sent and nobody has accepted yet."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: UUID
    email: str


class RosterOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    members: tuple[MemberOut, ...]
    invitations: tuple[PendingOut, ...]


class AccountOut(BaseModel):
    signed_in: bool
    email: str | None = None
    firms: tuple[Firm, ...] = ()
    invitations: tuple[InvitationOut, ...] = ()


_INVITATIONS = TypeAdapter(tuple[InvitationOut, ...])
_ID = TypeAdapter(UUID)
_ROSTER = TypeAdapter(RosterOut)


def _parse[T](adapter: TypeAdapter[T], reply: Any) -> T:
    """Supabase's answer in our shape, or a 503: a wrong shape means ``firms.sql`` differs."""
    try:
        return adapter.validate_python(reply)
    except ValidationError:
        raise HTTPException(503, UNAVAILABLE) from None


def add_firm_routes(app: FastAPI, auth: Auth, token: str) -> None:
    router = guarded_router(token)

    def call(request: Request, name: str, **args: str) -> Any:
        try:
            return auth.call(request, name, args)
        except SupabaseError as exc:  # only a refusal arrives here
            status, message = REFUSALS[exc.reason or "not_found"]
            raise HTTPException(status, message) from None

    @router.get("/account")
    def account(request: Request) -> AccountOut:
        """Who is signed in, their firms and their invitations; ``signed_in: false`` if nobody."""
        try:
            session = auth.user(request)
        except HTTPException as exc:
            if exc.status_code == 401:  # noqa: PLR2004 (the HTTP status)
                return AccountOut(signed_in=False)
            raise
        return AccountOut(
            signed_in=True,
            email=session.email,
            firms=auth.firms(request, fresh=True),
            invitations=_parse(_INVITATIONS, call(request, "my_invitations")),
        )

    @router.post("/firms")
    def create_firm(request: Request, body: CreateFirmIn) -> CreatedOut:
        created = _parse(_ID, call(request, "create_firm", firm_name=body.name))
        auth.forget_firms()
        return CreatedOut(id=created)

    @router.get("/firms/{firm_id}/roster")
    def roster(request: Request, firm_id: UUID) -> RosterOut:
        return _parse(_ROSTER, call(request, "firm_roster", target_firm=str(firm_id)))

    @router.post("/firms/{firm_id}/invitations")
    def invite(request: Request, firm_id: UUID, body: InviteIn) -> CreatedOut:
        reply = call(request, "invite", target_firm=str(firm_id), invitee_email=body.email)
        return CreatedOut(id=_parse(_ID, reply))

    @router.delete("/firms/{firm_id}/invitations/{invitation_id}", status_code=204)
    def revoke(request: Request, firm_id: UUID, invitation_id: UUID) -> Response:
        call(request, "revoke_invitation", target_firm=str(firm_id), invitation=str(invitation_id))
        return Response(status_code=204)

    @router.delete("/firms/{firm_id}/members/{user_id}", status_code=204)
    def remove(request: Request, firm_id: UUID, user_id: UUID) -> Response:
        call(request, "remove_member", target_firm=str(firm_id), member=str(user_id))
        auth.forget_firms()
        return Response(status_code=204)

    @router.post("/invitations/{invitation_id}/accept")
    def accept(request: Request, invitation_id: UUID) -> CreatedOut:
        joined = _parse(_ID, call(request, "accept_invitation", invitation=str(invitation_id)))
        auth.forget_firms()
        return CreatedOut(id=joined)

    @router.post("/invitations/{invitation_id}/decline", status_code=204)
    def decline(request: Request, invitation_id: UUID) -> Response:
        call(request, "decline_invitation", invitation=str(invitation_id))
        return Response(status_code=204)

    app.include_router(router)
