"""Lets several copies of a program run while only one works.

The lock belongs to a database connection, so PostgreSQL frees it the moment that program
dies, and a waiting copy takes over.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

log = logging.getLogger(__name__)
DISPATCHER = 7_210_001
RELAY = 7_210_002
TRIAGE = 7_210_003


async def lead(
    engine: AsyncEngine, lock: int, work: Callable[[], Awaitable[object]], interval: float
) -> None:
    """Wait to become the active copy, then work until the connection is lost."""
    async with engine.connect() as raw:
        connection = await raw.execution_options(isolation_level="AUTOCOMMIT")
        while not await connection.scalar(select(func.pg_try_advisory_lock(lock))):  # noqa: ASYNC110
            await asyncio.sleep(1)
        log.info("this copy is now active")
        try:
            while True:
                started = time.monotonic()
                await connection.execute(text("SELECT 1"))  # still connected, so still leading
                await work()
                # A steady beat: when there is a lot to do, the next turn starts almost at once.
                await asyncio.sleep(max(0.01, interval - (time.monotonic() - started)))
        finally:
            # Do not return a connection that holds the lock to the pool.
            await connection.invalidate()


async def lead_forever(
    engine: AsyncEngine, lock: int, work: Callable[[], Awaitable[object]], interval: float
) -> None:
    while True:
        try:
            await lead(engine, lock, work, interval)
        except Exception:
            log.exception("stopped, starting again")
            await asyncio.sleep(1)
