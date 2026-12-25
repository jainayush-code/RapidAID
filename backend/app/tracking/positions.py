"""Latest unit positions: Redis for the live map, PostgreSQL for dispatch.

Every report goes to Redis at once. The database gets one batched update every few
seconds, because 2,000 units reporting every 4 seconds would otherwise be 500 writes a
second to the table that bookings lock.
"""

import json
import logging
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = logging.getLogger(__name__)
KEY = "positions"
REST_SECONDS = 5.0

SAVE = text("""
    UPDATE ambulances
    SET latitude = report.latitude, longitude = report.longitude, last_seen_at = report.at
    FROM unnest(CAST(:ids AS bigint[]), CAST(:latitudes AS float8[]),
                CAST(:longitudes AS float8[]), CAST(:times AS timestamptz[]))
         AS report(id, latitude, longitude, at)
    WHERE ambulances.id = report.id
      AND (last_seen_at IS NULL OR last_seen_at < report.at)
""")


@dataclass(frozen=True)
class Fix:
    latitude: float
    longitude: float
    at: datetime


class Positions:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.redis = redis
        self.sessions = sessions
        self.unsaved: dict[int, Fix] = {}
        # What this gateway heard itself, so its own map survives a Redis outage.
        self.heard: dict[int, Fix] = {}
        self.resting_until = 0.0

    async def report(self, unit_id: int, latitude: float, longitude: float) -> None:
        fix = Fix(latitude, longitude, datetime.now(UTC))
        self.unsaved[unit_id] = self.heard[unit_id] = fix
        if time.monotonic() < self.resting_until:
            return
        value = json.dumps([latitude, longitude, fix.at.timestamp()])
        try:
            await self.redis.hset(KEY, str(unit_id), value)
        except Exception as error:
            self._rest(error)

    async def latest(self) -> dict[int, Fix]:
        found = dict(self.heard)
        if time.monotonic() < self.resting_until:
            return found
        try:
            stored = await cast("Awaitable[dict[bytes, bytes]]", self.redis.hgetall(KEY))
        except Exception as error:
            self._rest(error)
            return found
        for key, value in stored.items():
            latitude, longitude, at = json.loads(value)
            fix = Fix(latitude, longitude, datetime.fromtimestamp(at, UTC))
            unit_id = int(key)
            if unit_id not in found or found[unit_id].at < fix.at:
                found[unit_id] = fix
        return found

    async def save(self) -> None:
        """Write everything reported since the last call as one statement."""
        batch, self.unsaved = self.unsaved, {}
        if not batch:
            return
        try:
            async with self.sessions() as session:
                await session.execute(
                    SAVE,
                    {
                        "ids": list(batch),
                        "latitudes": [fix.latitude for fix in batch.values()],
                        "longitudes": [fix.longitude for fix in batch.values()],
                        "times": [fix.at for fix in batch.values()],
                    },
                )
                await session.commit()
        except Exception:
            # Keep them for the next round, unless a newer report has arrived meanwhile.
            self.unsaved = batch | self.unsaved
            raise

    def _rest(self, error: Exception) -> None:
        self.resting_until = time.monotonic() + REST_SECONDS
        log.warning("live positions cannot use redis: %s", type(error).__name__)
