from collections.abc import AsyncIterator
from typing import Annotated

import asyncpg
from fastapi import Depends, Request
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as NoFreeConnection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings


def connect(settings: Settings, connections: int = 2) -> AsyncEngine:
    """The same careful settings for every program. `connections` stay open, and up to 5 more
    are opened when busy. All programs together must stay below PostgreSQL's limit."""
    return create_async_engine(
        str(settings.database_url),
        pool_pre_ping=True,
        pool_size=connections,
        max_overflow=5,
        # Too busy: say so quickly. A caller who waits 30 seconds for an error has lost them.
        pool_timeout=5,
        # Compiling a query helps long reports. Here it only slowed down short ones.
        connect_args={"server_settings": {"jit": "off"}},
    )


def is_outage(error: BaseException) -> bool:
    """True if the database could not be reached, so trying again later makes sense."""
    if isinstance(error, DBAPIError) and error.connection_invalidated:
        return True
    return isinstance(
        error,
        OSError  # includes refused connections, unknown hosts and timeouts
        | InterfaceError
        | OperationalError
        | NoFreeConnection
        | asyncpg.PostgresConnectionError
        | asyncpg.OperatorInterventionError,  # shutting down, or still starting
    )


class Base(DeclarativeBase):
    """The migrations define the tables; the models only map to them."""


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_session)]
