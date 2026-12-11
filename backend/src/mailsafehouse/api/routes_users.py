"""User management: list users, manage local break-glass accounts."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from mailsafehouse.api.deps import AdminDep, ServicesDep, client_ip
from mailsafehouse.api.routes_auth import EnrolmentOut
from mailsafehouse.auth import local
from mailsafehouse.auth.passwords import PasswordPolicyError
from mailsafehouse.auth.sessions import end_user_sessions
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.core.branding import Branding
from mailsafehouse.db.models import AuthSource, UserAccount, UserRole

LAST_ADMIN = "this is the last break-glass admin; create another first"
LAST_ADMIN_RESET = (
    "this is the last break-glass admin; create another first,"
    " or run mailsafehouse reset-local-admin on the server"
)

router = APIRouter(prefix="/api/v1/users", tags=["users"])


class UserOut(BaseModel):
    """A user as listed in the UI."""

    id: int
    source: AuthSource
    username: str
    display_name: str
    role: UserRole | None
    disabled: bool
    totp_confirmed: bool
    recovery_codes_left: int
    locked_until: datetime | None
    last_login_at: datetime | None


class NewLocalUser(BaseModel):
    """Create another break-glass admin."""

    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str = Field("", max_length=128)


class ResetLocalUser(BaseModel):
    """Reset a break-glass admin's authenticator and recovery codes."""

    password: str | None = Field(None, max_length=256, description="New password; omit to keep")


class UserUpdate(BaseModel):
    """Enable or disable a user."""

    disabled: bool


def _out(u: UserAccount) -> UserOut:
    return UserOut(
        id=u.id,
        source=u.source,
        username=u.username,
        display_name=u.display_name,
        role=u.role,
        disabled=u.disabled,
        totp_confirmed=u.totp_confirmed,
        recovery_codes_left=len(u.recovery_codes) if u.source is AuthSource.LOCAL else 0,
        locked_until=u.locked_until,
        last_login_at=u.last_login_at,
    )


@router.get("", response_model=list[UserOut])
async def list_users(services: ServicesDep, _: AdminDep) -> list[UserOut]:
    """List local and Entra users (Entra users appear after their first sign-in)."""
    async with services.db.session() as s:
        users = (
            await s.execute(select(UserAccount).order_by(UserAccount.source, UserAccount.username))
        ).scalars()
        return [_out(u) for u in users]


@router.post("/local", response_model=EnrolmentOut, status_code=status.HTTP_201_CREATED)
async def create_local_user(
    body: NewLocalUser, request: Request, services: ServicesDep, principal: AdminDep
) -> EnrolmentOut:
    """Create another break-glass admin. They activate it with ``/auth/local/confirm``."""
    async with services.db.session() as s:
        branding = await settings_store.load(s, Branding)
        try:
            enrol = await local.create_local_admin(
                s,
                services.secrets,
                body.username,
                body.password,
                issuer=branding.product_name,
                display_name=body.display_name,
            )
        except (PasswordPolicyError, ValueError) as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await audit(
            s,
            principal.username,
            "users.local.create",
            target=body.username.lower(),
            ip=client_ip(request),
        )
    return EnrolmentOut(
        username=body.username.strip().lower(),
        totp_secret=enrol.totp_secret,
        totp_uri=enrol.totp_uri,
        recovery_codes=enrol.recovery_codes,
    )


@router.post("/{user_id}/reset", response_model=EnrolmentOut)
async def reset_local_user(
    user_id: int, body: ResetLocalUser, request: Request, services: ServicesDep, principal: AdminDep
) -> EnrolmentOut:
    """Issue a new authenticator secret, recovery codes and optionally password for a local user.

    The last usable break-glass admin cannot be reset here: until the new
    authenticator is confirmed there would be no way in when Microsoft 365
    is down. Create another first, or use ``mailsafehouse reset-local-admin`` on the
    server.
    """
    async with services.db.session() as s:
        try:
            user = await local.keep_a_break_glass_admin(s, user_id)
        except local.LastBreakGlassError:
            raise HTTPException(status.HTTP_409_CONFLICT, LAST_ADMIN_RESET) from None
        if user is None or user.source is not AuthSource.LOCAL:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such local user")
        branding = await settings_store.load(s, Branding)
        try:
            enrol = await local.reset_credentials(
                s, services.secrets, user, password=body.password, issuer=branding.product_name
            )
        except PasswordPolicyError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await end_user_sessions(s, user.id)
        await audit(
            s, principal.username, "users.local.reset", target=user.username, ip=client_ip(request)
        )
        return EnrolmentOut(
            username=user.username,
            totp_secret=enrol.totp_secret,
            totp_uri=enrol.totp_uri,
            recovery_codes=enrol.recovery_codes,
        )


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int, body: UserUpdate, request: Request, services: ServicesDep, principal: AdminDep
) -> UserOut:
    """Disable or re-enable a user. Disabling ends their sessions.

    The last usable local admin cannot be disabled: without one there is no
    way in when Microsoft 365 is down.
    """
    async with services.db.session() as s:
        if body.disabled and user_id == principal.user_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "you cannot disable your own account")
        try:
            user = (
                await local.keep_a_break_glass_admin(s, user_id)
                if body.disabled
                else await s.get(UserAccount, user_id)
            )
        except local.LastBreakGlassError:
            raise HTTPException(status.HTTP_409_CONFLICT, LAST_ADMIN) from None
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such user")
        user.disabled = body.disabled
        if body.disabled:
            await end_user_sessions(s, user.id)
        await audit(
            s,
            principal.username,
            "users.update",
            target=user.username,
            details={"disabled": body.disabled},
            ip=client_ip(request),
        )
        return _out(user)
