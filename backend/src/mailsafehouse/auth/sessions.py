"""Server-side sessions.

The browser gets a random token in an ``HttpOnly``, ``Secure``,
``SameSite=Lax`` cookie; the database stores only its SHA-256. Every session
also has a CSRF token that state-changing requests must echo in the
``X-CSRF-Token`` header.

Lifetimes are shorter for break-glass sessions, which should only be used
for the emergency at hand.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from mailsafehouse.db.models import AuthSource, UserAccount, UserRole, UserSession

COOKIE_NAME = "mailsafehouse_session"


@dataclass(frozen=True, slots=True)
class SessionPolicy:
    """Idle and absolute session lifetimes.

    Attributes:
        idle: Session ends after this long without requests.
        absolute: Session ends this long after sign-in regardless of activity.
    """

    idle: timedelta
    absolute: timedelta


POLICIES = {
    AuthSource.ENTRA: SessionPolicy(idle=timedelta(hours=1), absolute=timedelta(hours=12)),
    AuthSource.LOCAL: SessionPolicy(idle=timedelta(minutes=30), absolute=timedelta(hours=4)),
}
# Avoid a database write on every request: refresh last_seen at most this often.
_TOUCH_INTERVAL = timedelta(minutes=1)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_session(
    s: AsyncSession,
    user: UserAccount,
    method: AuthSource,
    role: UserRole,
    *,
    ip: str | None,
    user_agent: str,
) -> tuple[str, UserSession]:
    """Start a session for a user who just signed in.

    Args:
        s: Open session; the caller commits.
        user: The signed-in user.
        method: How they signed in.
        role: Their role for this session.
        ip: Client IP address.
        user_agent: Client user agent.

    Returns:
        ``(token, row)``: the cookie value and the stored session.
    """
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    row = UserSession(
        id=_hash(token),
        user_fk=user.id,
        auth_method=method,
        role=role,
        csrf_token=secrets.token_urlsafe(24),
        created_at=now,
        last_seen_at=now,
        expires_at=now + POLICIES[method].absolute,
        source_ip=ip,
        user_agent=user_agent[:500],
    )
    s.add(row)
    await s.flush()
    return token, row


async def load_session(s: AsyncSession, token: str) -> UserSession | None:
    """Return the live session for a cookie token, refreshing its idle timer.

    Expired sessions and sessions of disabled users are deleted.

    Args:
        s: Open session; the caller commits.
        token: Cookie value.

    Returns:
        The session (with ``user`` loaded) or ``None``.
    """
    row = (
        await s.execute(
            select(UserSession)
            .options(selectinload(UserSession.user))
            .where(UserSession.id == _hash(token))
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    now = datetime.now(UTC)
    policy = POLICIES[row.auth_method]
    if now >= row.expires_at or now - row.last_seen_at >= policy.idle or row.user.disabled:
        await s.delete(row)
        return None
    if now - row.last_seen_at >= _TOUCH_INTERVAL:
        row.last_seen_at = now
    return row


async def end_session(s: AsyncSession, token: str) -> None:
    """Sign out: delete one session.

    Args:
        s: Open session; the caller commits.
        token: Cookie value.
    """
    await s.execute(delete(UserSession).where(UserSession.id == _hash(token)))


async def end_user_sessions(s: AsyncSession, user_id: int) -> None:
    """Delete every session of a user (password reset, disable, role change).

    Args:
        s: Open session; the caller commits.
        user_id: User ID.
    """
    await s.execute(delete(UserSession).where(UserSession.user_fk == user_id))


async def purge_expired(s: AsyncSession) -> None:
    """Delete sessions past their absolute expiry.

    Args:
        s: Open session; the caller commits.
    """
    await s.execute(delete(UserSession).where(UserSession.expires_at < datetime.now(UTC)))
