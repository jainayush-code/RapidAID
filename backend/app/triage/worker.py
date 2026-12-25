"""Asks a language model for a second opinion. Run with: python -m app.triage.worker

A program of its own: an SOS is saved and an ambulance is sent without waiting for it. If it is
slow, down or not started at all, only the second opinion is missing.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - see that file
from app.core.config import get_settings
from app.core.db import connect
from app.core.leader import TRIAGE, lead_forever
from app.core.live import Live
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.incidents.domain import Kind
from app.incidents.models import Incident
from app.incidents.service import NOT_AT_THE_PATIENT, raise_severity
from app.triage.model import LanguageModel

log = logging.getLogger("app.triage")
AT_ONCE = 4
USEFUL_FOR = timedelta(minutes=10)  # later, a crew is with the patient or knows more


class SecondOpinions:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], model: LanguageModel, live: Live
    ) -> None:
        self.sessions = sessions
        self.model = model
        self.live = live

    async def run_once(self) -> None:
        if self.model.resting:
            return
        async with self.sessions() as session:
            rows = await session.execute(
                select(Incident.id, Incident.kind, Incident.note)
                .where(
                    Incident.note.is_not(None),
                    Incident.model_asked_at.is_(None),
                    Incident.status.in_(NOT_AT_THE_PATIENT),
                    Incident.severity > 1,  # nothing left to raise
                    Incident.created_at > datetime.now(UTC) - USEFUL_FOR,
                )
                .order_by(Incident.id)
                .limit(AT_ONCE)
            )
            waiting = rows.all()
        for result in await asyncio.gather(
            *(self.ask(i, Kind(k), note) for i, k, note in waiting if note), return_exceptions=True
        ):
            if isinstance(result, BaseException):
                log.error("second opinion failed", exc_info=result)

    async def ask(self, incident_id: int, kind: Kind, note: str) -> None:
        opinion = await self.model.second_opinion(note, kind)  # no transaction is open meanwhile
        if opinion is None:
            return  # asked again next time, until it is too late to matter
        async with self.sessions() as session:
            driver_id = await raise_severity(session, incident_id, opinion)
            await session.execute(
                update(Incident)
                .where(Incident.id == incident_id)
                .values(model_asked_at=datetime.now(UTC))
            )
            await session.commit()
        await self.live.trip_changed(driver_id)


async def main() -> None:
    settings = get_settings()
    configure_telemetry("triage", settings)
    configure_logging(settings.log_level)
    if settings.demo_password:
        raise SystemExit("Not on a public demo: what visitors type is not kept, or sent anywhere")
    if not LanguageModel.configured(settings):
        raise SystemExit("Set LLM_URL and LLM_MODEL to get second opinions from a language model")
    engine = connect(settings)
    sessions = async_sessionmaker[AsyncSession](engine, expire_on_commit=False)
    live = Live(Redis.from_url(str(settings.redis_url)))
    opinions = SecondOpinions(sessions, LanguageModel(settings), live)
    await lead_forever(engine, TRIAGE, opinions.run_once, 1.0)


if __name__ == "__main__":
    asyncio.run(main())
