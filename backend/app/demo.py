"""Keeps the demo city alive: ambulances drive, patients call and beds become free again.

It uses the public API and live connection like any phone, with the demo accounts, so it can
do nothing a person could not. Run with:

    python -m app.demo             until stopped
    python -m app.demo accident    15 patients in one place, to try surge mode
"""

import asyncio
import logging
import os
import random
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from websockets.asyncio.client import ClientConnection, connect

from app.core.logging import configure_logging
from app.dispatch.travel import Point, estimate
from app.incidents.domain import Kind
from app.seed import STAFF
from app.triage.evaluate import cases

log = logging.getLogger("app.demo")
API = os.environ.get("API_URL", "http://api:8000") + "/api/v1"
TRACKING = os.environ.get("TRACKING_URL", "ws://tracking:8001")
UNITS = int(os.environ.get("DEMO_UNITS", "14"))  # the other drivers are left for visitors
SECONDS_BETWEEN_CALLS = float(os.environ.get("DEMO_SECONDS_BETWEEN_CALLS", "45"))
CENTRE = (26.91, 75.79)
TICK = 2.0
FASTER_THAN_REAL = 6  # so that a visitor sees a whole trip in a few minutes
MOST_OPEN_CASES = 8
FEW_BEDS, REFILLED_BEDS = 3, 10
ACCIDENT_PATIENTS = 15
TOKEN_SECONDS = 13 * 60  # a little less than it is good for
FIRST_WAIT, LONGEST_WAIT = 5.0, 300.0
# Checking a password is slow on purpose. Twenty at once would stop a small server.
one_at_a_time = asyncio.Lock()
chance = random.Random()  # noqa: S311 - decides who calls next, not a secret


class NoAccount(Exception):
    pass


def step_towards(start: Point, end: Point, seconds: float) -> Point:
    """Where a unit is after driving this long. It ends exactly at its goal."""
    total = estimate(start, end) / FASTER_THAN_REAL
    if total <= seconds:
        return end
    part = seconds / total
    return start[0] + part * (end[0] - start[0]), start[1] + part * (end[1] - start[1])


class Person:
    def __init__(self, http: httpx2.AsyncClient, name: str) -> None:
        self.http, self.name = http, name
        self.token, self.token_until = "", 0.0

    async def sign_in(self) -> None:
        """Keeps the current sign-in while it lasts, also after a lost connection."""
        if time.monotonic() < self.token_until:
            return
        body = {"email": f"{self.name}@example.com", "password": os.environ["DEMO_PASSWORD"]}
        async with one_at_a_time:
            reply = await self.http.post(f"{API}/auth/login", json=body, timeout=60)
        if reply.status_code == 401:
            raise NoAccount(self.name)
        self.token = reply.raise_for_status().json()["access_token"]
        self.token_until = time.monotonic() + TOKEN_SECONDS

    async def ask(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        """The answer, or None if it was refused: the city has moved on, so look again."""
        reply = await self.http.request(
            method,
            API + path,
            json=body,
            headers={"Authorization": f"Bearer {self.token}", **headers},
        )
        if reply.status_code in (404, 409):
            return None
        if reply.status_code == 401:
            self.token_until = 0.0
        return reply.raise_for_status().json() if reply.status_code != 204 else None

    async def shift(self) -> None:
        """What this person does until something interrupts them."""
        raise NotImplementedError


class Crew(Person):
    """One ambulance. A shift ends when the sign-in does, and the next one continues the trip."""

    async def shift(self) -> None:
        await self.sign_in()
        unit = await self.ask("GET", "/ambulances/mine")
        self.place: Point = (unit["latitude"], unit["longitude"])
        place = {"latitude": self.place[0], "longitude": self.place[1]}
        await self.ask("PATCH", "/ambulances/mine", {"online": True, **place})
        self.changed = asyncio.Event()
        self.changed.set()
        async with connect(f"{TRACKING}/ws/driver") as socket:
            await socket.send(f'{{"token":"{self.token}"}}')
            async with asyncio.TaskGroup() as both:
                both.create_task(self.listen(socket))
                both.create_task(self.work(socket))

    async def listen(self, socket: ClientConnection) -> None:
        async for message in socket:
            if "changed" in str(message):
                self.changed.set()
        raise ConnectionError("the live connection ended")

    async def work(self, socket: ClientConnection) -> None:
        trip: dict[str, Any] | None = None
        asked = pause_until = 0.0
        while True:
            now = time.monotonic()
            if self.changed.is_set() or now - asked > 20:
                self.changed.clear()
                asked = now
                before, trip = trip, await self.ask("GET", "/trips/current")
                if trip and (before or {}).get("id") != trip["id"]:
                    pause_until = now + chance.uniform(2, 6)  # reads the offer first
            if trip and now >= pause_until and (seconds := await self.act(trip)) is not None:
                pause_until = now + seconds
                self.changed.set()
            await socket.send(f'{{"latitude":{self.place[0]},"longitude":{self.place[1]}}}')
            await asyncio.sleep(TICK)

    async def act(self, trip: dict[str, Any]) -> float | None:
        """Drive, or take the next step of the trip. Returns how long that step keeps them."""
        path, status = f"/trips/{trip['id']}", trip["status"]
        if status == "offered":
            await self.ask("POST", f"{path}/accept")
            return 0
        if status == "at_pickup":
            await self.ask("POST", f"{path}/advance", {"step": "depart"})
            return 0
        goal = trip if status == "accepted" else trip["hospital"]
        if goal is None:
            return None  # no bed yet: wait with the patient, a bed is being looked for
        self.place = step_towards(self.place, (goal["latitude"], goal["longitude"]), TICK)
        if self.place != (goal["latitude"], goal["longitude"]):
            return None
        step = "arrive" if status == "accepted" else "complete"
        await self.ask("POST", f"{path}/advance", {"step": step})
        return 10


class Ward(Person):
    """Discharges patients, or every bed would be full within a day."""

    async def shift(self) -> None:
        await self.sign_in()
        hospital = (await self.ask("GET", "/auth/me"))["hospital_id"]
        for _ in range(10):
            for bed, free in (await self.ask("GET", f"/hospitals/{hospital}/beds")).items():
                if free < FEW_BEDS:
                    body = {"available": REFILLED_BEDS}
                    await self.ask("PUT", f"/hospitals/{hospital}/beds/{bed}", body)
            await asyncio.sleep(60)


class Calls(Person):
    async def shift(self) -> None:
        await self.sign_in()
        for _ in range(10):
            newest = (await self.ask("GET", "/incidents?limit=100"))["items"]
            open_cases = [i for i in newest if i["status"] not in ("completed", "cancelled")]
            if len(open_cases) < MOST_OPEN_CASES:
                await self.call((chance.gauss(CENTRE[0], 0.03), chance.gauss(CENTRE[1], 0.03)))
            await asyncio.sleep(chance.uniform(0.5, 1.5) * SECONDS_BETWEEN_CALLS)

    async def call(self, place: Point, kind: Kind | None = None) -> None:
        note = None
        if kind is None:  # what they write often says more than the answers they press
            invented = chance.choice(cases())
            kind, note = invented.kind, invented.text
        body = {
            "latitude": place[0],
            "longitude": place[1],
            "awake": chance.choices(["yes", "no"], [6, 1])[0],
            "breathing": "yes",
            "bleeding": chance.choices(["no", "yes"], [5, 1])[0],
            "kind": kind,
            "note": note,
        }
        await self.ask("POST", "/incidents", body, **{"Idempotency-Key": uuid.uuid4().hex})

    async def accident(self) -> None:
        await self.sign_in()
        place = chance.gauss(CENTRE[0], 0.02), chance.gauss(CENTRE[1], 0.02)
        for _ in range(ACCIDENT_PATIENTS):
            near = chance.gauss(place[0], 0.002), chance.gauss(place[1], 0.002)
            await self.call(near, Kind.ACCIDENT)


async def forever(name: str, shift: Callable[[], Awaitable[None]]) -> None:
    await asyncio.sleep(chance.uniform(0, 5))  # not all at the same moment
    wait = FIRST_WAIT
    while True:
        started = time.monotonic()
        try:
            await shift()
        except NoAccount:
            log.warning("%s has no demo account here", name)
            return
        except Exception as error:  # a restart or outage: carry on afterwards
            log.info("%s starts again after %s", name, type(error).__name__)
            # Wait twice as long after each quick failure, so that a struggling service gets
            # the time to recover instead of more work.
            quick = time.monotonic() - started < 60
            wait = min(LONGEST_WAIT, wait * 2) if quick else FIRST_WAIT
            await asyncio.sleep(chance.uniform(0.5, 1) * wait)


async def main() -> None:
    configure_logging("INFO")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    async with httpx2.AsyncClient(timeout=10) as http:
        calls = Calls(http, "dispatcher")
        if sys.argv[1:] == ["accident"]:
            await calls.accident()
            print(f"{ACCIDENT_PATIENTS} patients are waiting. Turn on surge mode.")
            return
        crews = [Crew(http, f"driver{n}") for n in range(1, UNITS + 1)]
        wards = [Ward(http, name) for name in STAFF]
        await asyncio.gather(*(forever(p.name, p.shift) for p in (*crews, *wards, calls)))


if __name__ == "__main__":
    asyncio.run(main())
