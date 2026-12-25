"""Rate limits counted in Redis.

If Redis is down, an SOS is let through: blocking a real call for help is worse than
allowing extra ones. Sign-in falls back to a counter in this process instead, so
stopping Redis does not open the door to password guessing.
"""

import asyncio
import logging
import time

from redis.asyncio import Redis

log = logging.getLogger(__name__)
REDIS_WAIT_SECONDS = 0.5
REDIS_REST_SECONDS = 5.0  # after a failure, so an outage does not slow every request


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.resting_until = 0.0
        self.local: dict[str, tuple[int, float]] = {}

    async def allow(self, key: str, maximum: int, seconds: int, *, fail_open: bool) -> bool:
        count = None
        if time.monotonic() >= self.resting_until:
            try:
                count = await asyncio.wait_for(self._count(key, seconds), REDIS_WAIT_SECONDS)
            except Exception as error:
                log.warning("rate limiter cannot use redis: %s", type(error).__name__)
                self.resting_until = time.monotonic() + REDIS_REST_SECONDS
        if count is None:
            if fail_open:
                return True
            count = self._count_locally(key, seconds)
        return count <= maximum

    async def _count(self, key: str, seconds: int) -> int:
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(f"limit:{key}", 0, ex=seconds, nx=True)
            pipe.incr(f"limit:{key}")
            return int((await pipe.execute())[1])

    def _count_locally(self, key: str, seconds: int) -> int:
        now = time.monotonic()
        # Forget finished windows so the dictionary cannot grow for ever.
        self.local = {k: v for k, v in self.local.items() if v[1] > now}
        count, ends = self.local.get(key, (0, now + seconds))
        self.local[key] = (count + 1, ends)
        return count + 1
