from collections.abc import AsyncIterator
from typing import Annotated

import asyncpg
from fastapi import Depends, Request
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase


def is_outage(error: BaseException) -> bool:
    """True if the database could not be reached, so trying again later makes sense."""
    if isinstance(error, DBAPIError) and error.connection_invalidated:
        return True
    return isinstance(
        error,
        OSError  # includes refused connections, unknown hosts and timeouts
        | InterfaceError
        | OperationalError
        | asyncpg.PostgresConnectionError
        | asyncpg.OperatorInterventionError,  # shutting down, or still starting
    )


class Base(DeclarativeBase):
    """The migrations define the tables; the models only map to them."""


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_session)]
