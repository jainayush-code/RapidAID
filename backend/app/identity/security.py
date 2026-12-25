"""Passwords, access tokens and the role checks used by every route."""

import asyncio
import hashlib
import os
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import Db
from app.identity.domain import Role
from app.identity.models import User

ACCESS_LIFETIME = timedelta(minutes=15)
hasher = PasswordHasher()
# Each check uses 64 MB on purpose. A small pool makes a burst of sign-ins wait its turn,
# instead of using up the memory that an SOS needs.
hashing = ThreadPoolExecutor(min(4, os.cpu_count() or 1), thread_name_prefix="password")
# Checked when the email is unknown, so the reply takes as long as a wrong password.
UNKNOWN_USER_HASH = hasher.hash("no account has this password")
bearer = HTTPBearer(auto_error=False)


async def hash_password(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(hashing, hasher.hash, password)


async def password_matches(password_hash: str, password: str) -> bool:
    try:
        return await asyncio.get_running_loop().run_in_executor(
            hashing, hasher.verify, password_hash, password
        )
    except VerificationError:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_access_token(user_id: int, settings: Settings) -> str:
    claims = {"sub": str(user_id), "exp": datetime.now(UTC) + ACCESS_LIFETIME}
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")


class InvalidToken(Exception):
    pass


async def user_from_token(
    session: AsyncSession, token: str, settings: Settings
) -> tuple[User, datetime]:
    """The user and when the token ends. Shared by HTTP requests and live connections."""
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
    except jwt.InvalidTokenError:
        raise InvalidToken from None
    # Read from the database every time, so a role change applies at once.
    user = await session.get(User, int(claims["sub"]))
    if user is None:
        raise InvalidToken
    return user, datetime.fromtimestamp(claims["exp"], UTC)


async def current_user(
    request: Request,
    session: Db,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    refused = HTTPException(401, "Sign in first", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise refused
    try:
        user, _ = await user_from_token(
            session, credentials.credentials, request.app.state.settings
        )
    except InvalidToken:
        raise refused from None
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def allow(*roles: Role) -> Callable[[User], Coroutine[Any, Any, User]]:
    async def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Your role cannot do this")
        return user

    return check


Caller = Annotated[User, Depends(allow(Role.CALLER, Role.DISPATCHER))]
Driver = Annotated[User, Depends(allow(Role.DRIVER))]
Dispatcher = Annotated[User, Depends(allow(Role.DISPATCHER))]
Admin = Annotated[User, Depends(allow(Role.ADMIN))]
