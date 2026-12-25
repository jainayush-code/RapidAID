"""Deletes the analytics copy, so the running program reads the whole stream again.

Run with: python -m app.analytics.rebuild
"""

import asyncio

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.analytics.models import AnalyticsOffset, TripEvent
from app.core.config import get_settings


async def rebuild(session: AsyncSession) -> None:
    # Places first: a running program locks them too, so it cannot save half-old work.
    await session.execute(delete(AnalyticsOffset))
    await session.execute(delete(TripEvent))
    await session.commit()


async def main() -> None:
    engine = create_async_engine(str(get_settings().database_url))
    async with AsyncSession(engine) as session:
        await rebuild(session)
    await engine.dispose()
    print("deleted; the analytics program is now reading every event again")


if __name__ == "__main__":
    asyncio.run(main())
