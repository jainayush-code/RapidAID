"""Road travel times from OSRM, or an estimate when OSRM is missing, slow or down."""

import asyncio
import logging
import math
import time
from collections.abc import Sequence

import httpx2

log = logging.getLogger(__name__)

Point = tuple[float, float]  # latitude, longitude
TIMEOUT_SECONDS = 2.0
FAILURES_TO_OPEN = 3
OPEN_SECONDS = 30.0
ROADS_ARE_LONGER = 1.3
METRES_PER_SECOND = 30 / 3.6  # 30 km/h, a cautious city average


def estimate(start: Point, end: Point) -> float:
    lat1, lon1, lat2, lon2 = (math.radians(value) for value in (*start, *end))
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    metres = 2 * 6_371_000 * math.asin(math.sqrt(min(1.0, a)))
    return metres * ROADS_ARE_LONGER / METRES_PER_SECOND


class TravelTimes:
    """After 3 failures in a row OSRM is left alone for 30 seconds, so a broken map
    service costs a few slow bookings instead of slowing every one."""

    def __init__(self, osrm_url: str | None, client: httpx2.AsyncClient | None = None) -> None:
        self.osrm_url = osrm_url.rstrip("/") if osrm_url else None
        self.client = client or httpx2.AsyncClient()
        self.failures = 0
        self.closed_until = 0.0

    async def close(self) -> None:
        await self.client.aclose()

    async def to_one(self, starts: Sequence[Point], end: Point) -> list[float]:
        fallback = [estimate(start, end) for start in starts]
        return await self._times([*starts, end], many="sources", fallback=fallback)

    async def from_one(self, start: Point, ends: Sequence[Point]) -> list[float]:
        fallback = [estimate(start, end) for end in ends]
        return await self._times([*ends, start], many="destinations", fallback=fallback)

    async def _times(self, points: list[Point], many: str, fallback: list[float]) -> list[float]:
        """The last point is the single end; the others are the many."""
        if not fallback or self.osrm_url is None or time.monotonic() < self.closed_until:
            return fallback
        one = "destinations" if many == "sources" else "sources"
        path = ";".join(f"{longitude},{latitude}" for latitude, longitude in points)
        query = {many: ";".join(map(str, range(len(fallback)))), one: str(len(fallback))}
        try:
            # A total limit: the client's own timeout restarts with each received chunk.
            async with asyncio.timeout(TIMEOUT_SECONDS):
                response = await self.client.get(
                    f"{self.osrm_url}/table/v1/driving/{path}", params=query
                )
            rows = response.raise_for_status().json()["durations"]
            found = [row[0] for row in rows] if many == "sources" else rows[0]
            if len(found) != len(fallback):
                raise ValueError("wrong number of travel times")
            # OSRM answers null when it knows no road between two points.
            times = [
                guess if seconds is None else float(seconds)
                for seconds, guess in zip(found, fallback, strict=True)
            ]
        except (
            httpx2.HTTPError,
            TimeoutError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ) as error:
            self.failures += 1
            if self.failures >= FAILURES_TO_OPEN:
                self.closed_until = time.monotonic() + OPEN_SECONDS
            log.warning("travel times estimated: %s", type(error).__name__)
            return fallback
        self.failures = 0
        return times
