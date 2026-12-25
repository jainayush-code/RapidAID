"""The background dispatcher. Run with: python -m app.dispatch.worker

Only one copy works at a time; others wait and take over if it stops. Booking would be
safe with several, but then a P3 could take the last unit while another copy was still
measuring roads for a P1. One queue, served in order, keeps the promise that P1 is first.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import exists, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

import app.models  # noqa: F401 - see that file
from app.core.config import get_settings
from app.core.db import connect
from app.core.leader import DISPATCHER, lead_forever
from app.core.live import Live
from app.core.logging import configure_logging
from app.core.telemetry import (
    configure_telemetry,
    unsent_events,
    unsent_seconds,
    waiting,
    waiting_seconds,
)
from app.dispatch import trips
from app.dispatch.alerts import update_alerts
from app.dispatch.booking import BED_HOLD, NEEDS_BED, ROUND, Booker, Outcome
from app.dispatch.matching import PriorityAware, WaitingIncident, queue_order
from app.dispatch.models import (
    Assignment,
    AssignmentStatus,
    BedHold,
    HoldStatus,
    surge_is_on,
)
from app.dispatch.release import lock_incident, release_bed
from app.dispatch.travel import TravelTimes
from app.events.outbox import OutboxEvent
from app.fleet.domain import UnitStatus
from app.fleet.models import Ambulance
from app.incidents.domain import Severity, TripStatus
from app.incidents.duplicates import suggest, unchecked
from app.incidents.models import Incident

log = logging.getLogger("app.dispatcher")
BATCH = 500
DUPLICATES_AT_ONCE = 50
ROUNDS = 10  # then look after offers, beds and alerts before serving more
RETIRE_AFTER = timedelta(minutes=5)
RETRY_AFTER_ERROR = timedelta(seconds=5)


class Dispatcher:
    def __init__(self, booker: Booker) -> None:
        self.booker = booker
        self.sessions = booker.sessions

    async def run_once(self) -> None:
        await self.expire_offers()
        await self.serve_queue()
        await self.suggest_duplicates()
        await self.look_after_beds()
        await self.raise_alerts()
        await self.measure_queue()
        await self.measure_outbox()
        await self.retire_silent_units()

    async def each(self, ids: list[int], work: Callable[[int], Awaitable[object]]) -> None:
        """One broken row must not stop the rest."""
        for item in ids:
            try:
                await work(item)
            except Exception:
                log.exception("%s failed for %s", work.__name__, item)

    async def expire_offers(self) -> None:
        async with self.sessions() as session:
            late = await session.scalars(
                select(Assignment.id)
                .where(
                    Assignment.status == AssignmentStatus.OFFERED,
                    Assignment.offer_expires_at <= datetime.now(UTC),
                )
                .limit(BATCH)
            )
            ids = list(late)

        async def expire(assignment_id: int) -> None:
            async with self.sessions() as session:
                unit = await trips.expire(session, assignment_id)
                await session.commit()
            if unit:
                log.info("offer expired", extra={"fields": {"assignment": assignment_id}})
                await self.booker.live.trip_changed(unit.driver_id)

        await self.each(ids, expire)

    async def waiting(self) -> list[WaitingIncident]:
        now = datetime.now(UTC)
        async with self.sessions() as session:
            rows = await session.execute(
                select(Incident.id, Incident.severity, Incident.created_at)
                .where(Incident.status == TripStatus.REQUESTED, Incident.next_attempt_at <= now)
                # P1 and P2 always fit in the batch, then whoever has waited longest.
                .order_by((Incident.severity <= Severity.P2).desc(), Incident.created_at)
                .limit(BATCH)
            )
            return queue_order(
                [WaitingIncident(i, Severity(s), (now - at).total_seconds()) for i, s, at in rows]
            )

    async def serve_queue(self) -> None:
        async with self.sessions() as session:
            surge = await surge_is_on(session)
        tried: set[int] = set()
        for _ in range(ROUNDS):
            # Read again before each round, so a P1 that has just arrived goes next.
            queue = [i for i in await self.waiting() if i.id not in tried]
            if queue and not await self.any_unit_free():
                # Stop, so that the next unit to free up goes to the front of the queue, and
                # not to whichever case we happen to have reached. Only a P1 may still get a
                # unit now, by calling one back from a minor case.
                queue = [i for i in queue if i.severity == Severity.P1]
            waiting = [i.id for i in queue[:ROUND]]
            if not waiting:
                return
            tried.update(waiting)
            results = await self.booker.serve(waiting, surge=surge and len(waiting) > 1)
            for incident_id, result in results.items():
                if isinstance(result, Exception):
                    log.error("dispatch failed for incident %s", incident_id, exc_info=result)
                    await self.postpone(incident_id)
            offered = [one for one, result in results.items() if result == Outcome.OFFERED]
            if offered:
                log.info("units offered", extra={"fields": {"incidents": offered}})

    async def any_unit_free(self) -> bool:
        query = text(
            "SELECT EXISTS (SELECT FROM ambulances"
            " WHERE status = 'available' AND last_seen_at >= :s)"
        )
        async with self.sessions() as session:
            return bool(await session.scalar(query, {"s": self.booker.seen_since()}))

    async def postpone(self, incident_id: int) -> None:
        """Keep a case that crashes from being retried in a tight loop."""
        try:
            async with self.sessions() as session:
                await session.execute(
                    update(Incident)
                    .where(Incident.id == incident_id)
                    .values(next_attempt_at=datetime.now(UTC) + RETRY_AFTER_ERROR)
                )
                await session.commit()
        except SQLAlchemyError:
            log.exception("could not postpone incident %s", incident_id)

    async def suggest_duplicates(self) -> None:
        """After serving the queue: a possible duplicate still gets its ambulance first."""
        async with self.sessions() as session:
            ids = await unchecked(session, DUPLICATES_AT_ONCE)
        notes_kept = self.booker.settings.demo_password is None

        async def check(incident_id: int) -> None:
            async with self.sessions() as session:
                await suggest(session, incident_id, notes_kept)
                await session.commit()

        await self.each(ids, check)

    async def look_after_beds(self) -> None:
        now = datetime.now(UTC)
        on_a_trip = select(Incident.id).where(Incident.status.in_(NEEDS_BED))
        async with self.sessions() as session:
            await session.execute(
                update(BedHold)
                .where(
                    BedHold.status == HoldStatus.HELD,
                    BedHold.expires_at < now + BED_HOLD / 2,
                    BedHold.incident_id.in_(on_a_trip),
                )
                .values(expires_at=now + BED_HOLD)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            unused = await session.scalars(
                select(BedHold.incident_id)
                .where(BedHold.status == HoldStatus.HELD, BedHold.expires_at <= now)
                .limit(BATCH)
            )
            release = list(unused)
            missing = await session.scalars(
                on_a_trip.where(
                    ~exists().where(
                        BedHold.incident_id == Incident.id, BedHold.status == HoldStatus.HELD
                    )
                )
                .order_by(Incident.severity, Incident.id)
                .limit(BATCH)
            )
            find = list(missing)

        async def release_unused(incident_id: int) -> None:
            async with self.sessions() as session:
                incident = await lock_incident(session, incident_id)
                if incident and incident.status not in NEEDS_BED:
                    await release_bed(session, incident)
                await session.commit()

        await self.each(release, release_unused)
        await self.each(find, self.booker.find_bed)

    async def measure_queue(self) -> None:
        now = datetime.now(UTC)
        async with self.sessions() as session:
            rows = await session.execute(
                select(Incident.severity, func.count(), func.min(Incident.waiting_since))
                .where(Incident.status.in_((TripStatus.REQUESTED, TripStatus.OFFERED)))
                .group_by(Incident.severity)
            )
            found = {severity: (count, oldest) for severity, count, oldest in rows}
        for severity in Severity:  # zeros too, or a gauge would keep its last value
            count, oldest = found.get(severity, (0, now))
            labels = {"severity": str(int(severity))}
            waiting.set(count, labels)
            waiting_seconds.set((now - oldest).total_seconds(), labels)

    async def measure_outbox(self) -> None:
        """Not done by the relay: if it is stuck or dead, its own number would stop too."""
        async with self.sessions() as session:
            row = await session.execute(
                select(func.count(), func.min(OutboxEvent.occurred_at)).where(
                    OutboxEvent.sent_at.is_(None)
                )
            )
            count, oldest = row.one()
        unsent_events.set(count)
        unsent_seconds.set((datetime.now(UTC) - oldest).total_seconds() if oldest else 0)

    async def raise_alerts(self) -> None:
        async with self.sessions() as session:
            await update_alerts(session, self.booker.settings)
            await session.commit()

    async def retire_silent_units(self) -> None:
        """A driver who closed the app without going offline should not look available."""
        async with self.sessions() as session:
            await session.execute(
                update(Ambulance)
                .where(
                    Ambulance.status == UnitStatus.AVAILABLE,
                    Ambulance.last_seen_at < datetime.now(UTC) - RETIRE_AFTER,
                )
                .values(status=UnitStatus.OFFLINE)
                .execution_options(synchronize_session=False)
            )
            await session.commit()


async def main() -> None:
    settings = get_settings()
    configure_telemetry("dispatcher", settings)
    configure_logging(settings.log_level)
    engine = connect(settings, connections=10)
    sessions = async_sessionmaker[AsyncSession](engine, expire_on_commit=False)
    travel = TravelTimes(str(settings.osrm_url) if settings.osrm_url else None)
    live = Live(Redis.from_url(str(settings.redis_url)))
    dispatcher = Dispatcher(Booker(sessions, travel, PriorityAware(), settings, live))
    await lead_forever(engine, DISPATCHER, dispatcher.run_once, settings.dispatch_interval_seconds)


if __name__ == "__main__":
    asyncio.run(main())
