import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import record
from app.identity.models import RefreshToken, User
from app.identity.security import UNKNOWN_USER_HASH, hash_token, password_matches

REFRESH_LIFETIME = timedelta(days=7)


async def check_password(session: AsyncSession, email: str, password: str) -> User | None:
    user = await session.scalar(select(User).where(User.email == email.lower()))
    matches = await password_matches(user.password_hash if user else UNKNOWN_USER_HASH, password)
    return user if matches else None


def start_session(session: AsyncSession, user_id: int, family: UUID | None = None) -> str:
    """Returns the refresh token. Only its hash is stored."""
    token = secrets.token_urlsafe(32)
    session.add(
        RefreshToken(
            user_id=user_id,
            family=family or uuid4(),
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + REFRESH_LIFETIME,
        )
    )
    return token


async def end_session(session: AsyncSession, family: UUID) -> bool:
    """Returns whether a live session was ended."""
    ended = await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family == family, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
        .returning(RefreshToken.id)
    )
    return ended.first() is not None


async def find_token(session: AsyncSession, token: str) -> RefreshToken | None:
    # Locked, so two requests with the same token cannot both rotate it.
    return await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(token)).with_for_update()
    )


async def rotate(session: AsyncSession, token: str) -> tuple[int, str] | None:
    """Swap a refresh token for a new one. The caller commits either way."""
    found = await find_token(session, token)
    if found is None:
        return None
    if found.revoked_at is not None:
        # An old token came back: someone copied it, so nobody keeps this session.
        # If it had already ended, this is only an old browser tab, not an alarm.
        if await end_session(session, found.family):
            record(session, found.user_id, "session.token_reused", f"user {found.user_id}")
        return None
    if found.expires_at <= datetime.now(UTC):
        return None
    found.revoked_at = datetime.now(UTC)
    return found.user_id, start_session(session, found.user_id, found.family)
