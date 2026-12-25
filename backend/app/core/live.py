"""Tells a driver's screen that their trip changed.

The message carries no details: the screen asks the API for them. So a lost message only
causes a short delay, never a wrong screen, and nothing private passes through Redis.
"""

import asyncio
import json
import logging
import time

from redis.asyncio import Redis

log = logging.getLogger(__name__)
CHANNEL = "trip-changed"
WAIT_SECONDS = 0.3
REST_SECONDS = 5.0  # after a failure, so a Redis outage does not slow every booking


class Live:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.resting_until = 0.0

    async def trip_changed(self, driver_id: int | None) -> None:
        """Call after the change is committed. Never fails: screens also check by themselves."""
        if driver_id is None or time.monotonic() < self.resting_until:
            return
        try:
            message = json.dumps({"driver_id": driver_id})
            await asyncio.wait_for(self.redis.publish(CHANNEL, message), WAIT_SECONDS)
        except Exception as error:
            self.resting_until = time.monotonic() + REST_SECONDS
            log.warning("could not announce a trip change: %s", type(error).__name__)
