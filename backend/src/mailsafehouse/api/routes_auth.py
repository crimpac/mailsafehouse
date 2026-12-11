"""Sign-in, sign-out, first-admin bootstrap and sign-in configuration."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from mailsafehouse.api.deps import AdminDep, PrincipalDep, ServicesDep, client_ip
from mailsafehouse.auth import local
from mailsafehouse.auth.entra import (
    EntraLogin,
    EntraLoginError,
    EntraSettings,
    certificate_credential,
    role_from_claims,
)
from mailsafehouse.auth.passwords import PasswordPolicyError
from mailsafehouse.auth.sessions import COOKIE_NAME, POLICIES, create_session, end_session
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.core.branding import Branding
from mailsafehouse.core.events import emit
from mailsafehouse.core.services import Services, app_key_context
from mailsafehouse.db.models import (
    USERNAME_MAX,
    AppPurpose,
    AppRegistration,
    AuthSource,
    Tenant,
    UserAccount,
    UserRole,
)
from mailsafehouse.modules.sdk import Severity

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
FLOW_COOKIE = "mailsafehouse_oidc"
FLOW_COOKIE_PATH = "/api/v1/auth/entra"


# --- models ---------------------------------------------------------------------


class SignInOptions(BaseModel):
    """What the sign-in page should offer."""

    entra_enabled: bool
    bootstrap_required: bool = Field(description="No usable local admin exists yet")


class SessionInfo(BaseModel):
    """The signed-in user."""

    username: str
    display_name: str
    role: UserRole
    method: AuthSource
    break_glass: bool
    csrf_token: str


class LocalLogin(BaseModel):
    """Break-glass sign-in."""

    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    code: str = Field(max_length=32, description="TOTP code or a recovery code")


class Bootstrap(BaseModel):
    """Create the first local admin."""

    setup_token: str = Field(max_length=128)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str = Field("", max_length=128)


class EnrolmentOut(BaseModel):
    """Shown once: authenticator secret and recovery codes."""

    username: str
    totp_secret: str
    totp_uri: str
    recovery_codes: list[str]


class ConfirmTotp(BaseModel):
    """Activate an account's authenticator with a first code."""

    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    code: str = Field(max_length=16)
    sign_in: bool = Field(
        False,
        description="Also sign in as this account (first-run setup: the code was just used)",
    )


class EntraConfigIn(EntraSettings):
    """Entra sign-in configuration; ``client_secret`` is write-only."""

    client_secret: str | None = Field(None, max_length=512)


class EntraConfigOut(EntraSettings):
    """Entra sign-in configuration as returned (never includes the secret)."""

    client_secret_set: bool
    redirect_uri: str


# --- helpers ----------------------------------------------------------------------


def _set_session_cookie(
    response: Response, services: Services, token: str, method: AuthSource
) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(POLICIES[method].absolute.total_seconds()),
        httponly=True,
        secure=services.settings.base_url.startswith("https://"),
        samesite="lax",
        path="/",
    )


def _redirect_uri(services: Services) -> str:
    return f"{services.settings.base_url.rstrip('/')}/api/v1/auth/entra/callback"


async def _entra_login(services: Services) -> EntraLogin:
    async with services.db.session() as s:
        cfg = await settings_store.load(s, EntraSettings)
        if not (cfg.enabled and cfg.tenant_id and cfg.client_id):
            raise EntraLoginError("Microsoft sign-in is not configured")
        credential: str | dict[str, str]
        if cfg.credential == "secret":
            secret = (
                await settings_store.load_secrets(s, EntraSettings.key, services.secrets)
            ).get("client_secret")
            if not secret:
                raise EntraLoginError("Microsoft sign-in has no client secret configured")
            credential = secret
        else:
            app = (
                await s.execute(
                    select(AppRegistration)
                    .join(Tenant)
                    .where(
                        Tenant.tenant_id == cfg.tenant_id,
                        AppRegistration.purpose == AppPurpose.SIGNIN,
                    )
                )
            ).scalar_one_or_none()
            if app is None:
                raise EntraLoginError("the sign-in app registration is missing; re-run setup")
            key = services.secrets.decrypt(app.private_key_enc, app_key_context(app)).decode()
            credential = certificate_credential(key, app.certificate_pem)
    kwargs: dict[str, Any] = {}
    if services.msal_app_factory is not None:
        kwargs["app_factory"] = services.msal_app_factory
    return EntraLogin(cfg.tenant_id, cfg.client_id, credential, **kwargs)


def _login_error_redirect(message: str) -> RedirectResponse:
    resp = RedirectResponse(f"/login?{urlencode({'error': message})}", status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(FLOW_COOKIE, path=FLOW_COOKIE_PATH)
    return resp


# --- public endpoints ---------------------------------------------------------------


@router.get("/options", response_model=SignInOptions)
async def sign_in_options(services: ServicesDep) -> SignInOptions:
    """Tell the sign-in page which methods are available."""
    async with services.db.session() as s:
        cfg = await settings_store.load(s, EntraSettings)
        bootstrap = not await local.has_local_admin(s)
    return SignInOptions(
        entra_enabled=cfg.enabled and bool(cfg.client_id), bootstrap_required=bootstrap
    )


@router.get("/session", response_model=SessionInfo)
async def session_info(principal: PrincipalDep) -> SessionInfo:
    """Return the signed-in user and the CSRF token for state-changing requests."""
    return SessionInfo(
        username=principal.username,
        display_name=principal.display_name,
        role=principal.role,
        method=principal.method,
        break_glass=principal.is_break_glass,
        csrf_token=principal.csrf_token,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, response: Response, services: ServicesDep, principal: PrincipalDep
) -> None:
    """Sign out of this session."""
    token = request.cookies.get(COOKIE_NAME, "")
    async with services.db.session() as s:
        await end_session(s, token)
        await audit(s, principal.username, "auth.logout", ip=client_ip(request))
    response.delete_cookie(COOKIE_NAME, path="/")


@router.post("/bootstrap", response_model=EnrolmentOut)
async def bootstrap(body: Bootstrap, request: Request, services: ServicesDep) -> EnrolmentOut:
    """Create the first local (break-glass) admin using the setup token.

    Only works while no usable local admin exists. The returned secret and
    recovery codes are shown once; then call ``/local/confirm`` with a code.
    """
    ip = client_ip(request)
    async with services.db.session() as s:
        if await local.has_local_admin(s):
            raise HTTPException(status.HTTP_409_CONFLICT, "an administrator already exists")
        if not await local.check_setup_token(s, body.setup_token.strip()):
            await audit(s, "anonymous", "auth.bootstrap.bad_token", ip=ip)
            bad = True
        else:
            bad = False
    if bad:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "setup token is not valid; see the api container log"
        )
    async with services.db.session() as s:
        # A previous, unfinished bootstrap attempt leaves an unconfirmed account; replace it.
        await s.execute(
            delete(UserAccount).where(
                UserAccount.source == AuthSource.LOCAL, ~UserAccount.totp_confirmed
            )
        )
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
        await audit(s, body.username.lower(), "auth.bootstrap.admin_created", ip=ip)
    return EnrolmentOut(
        username=body.username.strip().lower(),
        totp_secret=enrol.totp_secret,
        totp_uri=enrol.totp_uri,
        recovery_codes=enrol.recovery_codes,
    )


@router.post("/local/confirm", response_model=SessionInfo | None)
async def confirm_local_totp(
    body: ConfirmTotp, request: Request, response: Response, services: ServicesDep
) -> SessionInfo | None:
    """Activate a new or reset local account by proving the authenticator works.

    With ``sign_in`` (first-run setup), also signs in as the account: the
    password and a fresh code were just checked, and the code cannot be
    used again for an ordinary sign-in until the next one appears.
    """
    ip = client_ip(request)
    async with services.db.session() as s:
        local_cfg = await settings_store.load(s, local.LocalAuthSettings)
        try:
            ok = await local.confirm_enrolment(
                s,
                services.secrets,
                local_cfg,
                username=body.username,
                password=body.password,
                code=body.code,
                ip=ip,
            )
        except local.LoginError as exc:
            await audit(
                s,
                body.username.lower()[:64],
                "auth.local.totp_confirm_failed",
                ip=ip,
                details={"reason": str(exc)},
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
        if ok:
            await local.clear_setup_token(s)
            await audit(s, body.username.lower(), "auth.local.totp_confirmed", ip=ip)
    if not ok:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "code, username or password is not correct"
        )
    if not body.sign_in:
        return None
    async with services.db.session() as s:
        user = (
            await s.execute(
                select(UserAccount).where(
                    UserAccount.username == body.username.strip().lower(),
                    UserAccount.source == AuthSource.LOCAL,
                )
            )
        ).scalar_one()
        user.last_login_at = datetime.now(UTC)
    if user.disabled:
        return None
    return await _start_local_session(services, request, response, user, False, via="enrolment")


async def _start_local_session(
    services: Services,
    request: Request,
    response: Response,
    user: UserAccount,
    used_recovery: bool,
    *,
    via: str = "login",
) -> SessionInfo:
    """Start a break-glass session: cookie, audit entry and alert.

    Args:
        services: Services.
        request: The request.
        response: Response to set the session cookie on.
        user: The signed-in account.
        used_recovery: Whether a recovery code was used.
        via: ``login``, or ``enrolment`` for first-run setup.

    Returns:
        The session.
    """
    ip = client_ip(request)
    async with services.db.session() as s:
        token, row = await create_session(
            s,
            user,
            AuthSource.LOCAL,
            user.role or UserRole.ADMIN,
            ip=ip,
            user_agent=request.headers.get("user-agent", ""),
        )
        remaining = len(user.recovery_codes)
        await audit(
            s,
            user.username,
            "auth.login.local",
            ip=ip,
            details={"recovery_code_used": used_recovery, "via": via},
        )
        await emit(
            s,
            "breakglass_login",
            Severity.WARNING,
            f"Break-glass sign-in by {user.username}"
            + (" using a recovery code" if used_recovery else ""),
            body={
                "username": user.username,
                "ip": ip,
                "recovery_code_used": used_recovery,
                "recovery_codes_left": remaining,
            },
        )
    _set_session_cookie(response, services, token, AuthSource.LOCAL)
    return SessionInfo(
        username=user.username,
        display_name=user.display_name,
        role=row.role,
        method=AuthSource.LOCAL,
        break_glass=True,
        csrf_token=row.csrf_token,
    )


@router.post("/local/login", response_model=SessionInfo)
async def local_login(
    body: LocalLogin, request: Request, response: Response, services: ServicesDep
) -> SessionInfo:
    """Break-glass sign-in with password and TOTP (or a recovery code).

    Every successful use raises a ``breakglass_login`` alert.
    """
    ip = client_ip(request)
    error: local.LoginError | None = None
    async with services.db.session() as s:
        local_cfg = await settings_store.load(s, local.LocalAuthSettings)
        try:
            user, used_recovery = await local.authenticate(
                s,
                services.secrets,
                local_cfg,
                username=body.username,
                password=body.password,
                code=body.code,
                ip=ip,
            )
        except local.LoginError as exc:
            error = exc
            await audit(
                s,
                body.username.lower()[:64],
                "auth.login.local.failed",
                ip=ip,
                details={"reason": str(exc)},
            )
            if exc.locked_now:
                await emit(
                    s,
                    "login_lockout",
                    Severity.WARNING,
                    "Break-glass account locked after repeated failed sign-ins: "
                    f"{body.username.lower()[:64]}",
                    body={"username": body.username.lower()[:64], "ip": ip},
                    dedup_key=f"login_lockout:{body.username.lower()[:64]}",
                )
    if error is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(error))

    return await _start_local_session(services, request, response, user, used_recovery)


@router.get("/entra/login", include_in_schema=True)
async def entra_login(services: ServicesDep) -> RedirectResponse:
    """Start "Sign in with Microsoft": redirects the browser to Entra."""
    try:
        flow = await (await _entra_login(services)).start(_redirect_uri(services))
    except EntraLoginError as exc:
        return _login_error_redirect(str(exc))
    resp = RedirectResponse(flow["auth_uri"], status.HTTP_303_SEE_OTHER)
    resp.set_cookie(
        FLOW_COOKIE,
        services.secrets.encrypt(json.dumps(flow).encode(), "oidc_flow"),
        max_age=600,
        httponly=True,
        secure=services.settings.base_url.startswith("https://"),
        samesite="lax",
        path=FLOW_COOKIE_PATH,
    )
    return resp


@router.get("/entra/callback", include_in_schema=False)
async def entra_callback(request: Request, services: ServicesDep) -> RedirectResponse:
    """Finish Entra sign-in, create the session and return to the app."""
    ip = client_ip(request)
    raw = request.cookies.get(FLOW_COOKIE)
    if not raw:
        return _login_error_redirect("sign-in expired or was started in another browser; try again")
    try:
        flow = json.loads(services.secrets.decrypt(raw, "oidc_flow"))
        claims = await (await _entra_login(services)).finish(flow, dict(request.query_params))
    except EntraLoginError as exc:
        async with services.db.session() as s:
            await audit(
                s, "anonymous", "auth.login.entra.failed", ip=ip, details={"reason": str(exc)}
            )
        return _login_error_redirect(str(exc))
    except Exception:  # undecryptable cookie, malformed flow
        return _login_error_redirect("sign-in could not be completed; try again")

    role = role_from_claims(claims)
    upn = str(claims.get("preferred_username") or claims.get("upn") or claims["oid"]).lower()
    upn = upn[:USERNAME_MAX]  # Entra allows 113 characters; claims are not ours to trust
    async with services.db.session() as s:
        if role is None:
            await audit(s, upn, "auth.login.entra.no_role", ip=ip)
        else:
            user = (
                await s.execute(select(UserAccount).where(UserAccount.entra_oid == claims["oid"]))
            ).scalar_one_or_none()
            if user is None:
                user = UserAccount(source=AuthSource.ENTRA, entra_oid=claims["oid"], username=upn)
                s.add(user)
            if user.disabled:
                role = None
                await audit(s, upn, "auth.login.entra.disabled", ip=ip)
            else:
                user.username = upn
                user.display_name = str(claims.get("name") or upn)[:USERNAME_MAX]
                user.email = str(claims.get("email") or upn)[:USERNAME_MAX]
                user.role = role
                user.last_login_at = datetime.now(UTC)
                await s.flush()
                token, _ = await create_session(
                    s,
                    user,
                    AuthSource.ENTRA,
                    role,
                    ip=ip,
                    user_agent=request.headers.get("user-agent", ""),
                )
                await audit(s, upn, "auth.login.entra", ip=ip, details={"role": role.value})
    if role is None:
        return _login_error_redirect(
            "your account has no Mail Safehouse role;"
            " ask an administrator to assign one in Entra ID"
        )
    resp = RedirectResponse("/", status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(FLOW_COOKIE, path=FLOW_COOKIE_PATH)
    _set_session_cookie(resp, services, token, AuthSource.ENTRA)
    return resp


# --- admin configuration -----------------------------------------------------------


@router.get("/entra/config", response_model=EntraConfigOut)
async def get_entra_config(services: ServicesDep, _: AdminDep) -> EntraConfigOut:
    """Return the Entra sign-in configuration."""
    async with services.db.session() as s:
        cfg = await settings_store.load(s, EntraSettings)
        secret_set = bool(
            (await settings_store.load_secrets(s, EntraSettings.key, services.secrets)).get(
                "client_secret"
            )
        )
    return EntraConfigOut(
        **cfg.model_dump(), client_secret_set=secret_set, redirect_uri=_redirect_uri(services)
    )


@router.put("/entra/config", response_model=EntraConfigOut)
async def put_entra_config(
    body: EntraConfigIn, request: Request, services: ServicesDep, principal: AdminDep
) -> EntraConfigOut:
    """Change the Entra sign-in configuration (normally set by the setup wizard)."""
    cfg = EntraSettings(**body.model_dump(exclude={"client_secret"}))
    async with services.db.session() as s:
        await settings_store.save(s, cfg)
        if body.client_secret:
            await settings_store.save_secrets(
                s, EntraSettings.key, {"client_secret": body.client_secret}, services.secrets
            )
        await audit(
            s,
            principal.username,
            "settings.auth.entra",
            ip=client_ip(request),
            details=cfg.model_dump() | {"client_secret_changed": bool(body.client_secret)},
        )
    return await get_entra_config(services, principal)


@router.get("/local/settings", response_model=local.LocalAuthSettings)
async def get_local_settings(services: ServicesDep, _: AdminDep) -> local.LocalAuthSettings:
    """Return break-glass sign-in settings."""
    async with services.db.session() as s:
        return await settings_store.load(s, local.LocalAuthSettings)


@router.put("/local/settings", response_model=local.LocalAuthSettings)
async def put_local_settings(
    body: local.LocalAuthSettings, request: Request, services: ServicesDep, principal: AdminDep
) -> local.LocalAuthSettings:
    """Change break-glass sign-in settings (e.g. allowed networks).

    Refused if it would lock out the admin making the change while they are
    signed in with a break-glass account.
    """
    ip = client_ip(request)
    if principal.is_break_glass and not body.allows(ip):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "these networks would exclude your current address"
        )
    async with services.db.session() as s:
        await settings_store.save(s, body)
        await audit(s, principal.username, "settings.auth.local", ip=ip, details=body.model_dump())
    return body
