"""Turns events into messages for people. Run with: python -m app.notifications.consumer"""

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - see that file
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.events.consumer import Handler, consume_forever
from app.events.schema import Event
from app.identity.domain import Role
from app.identity.models import User
from app.notifications.domain import messages_for
from app.notifications.models import Notification

NAME = "notifications"


def notifier(sessions: async_sessionmaker[AsyncSession]) -> Handler:
    async def notify(event: Event) -> None:
        messages = messages_for(event)
        async with sessions() as session:
            wanted: list[tuple[int, str]] = []
            if messages.caller:
                wanted.append((event.payload.caller_id, messages.caller))
            if messages.hospital and event.payload.hospital_id is not None:
                staff = await session.scalars(
                    select(User.id).where(
                        User.role == Role.HOSPITAL, User.hospital_id == event.payload.hospital_id
                    )
                )
                wanted += [(user_id, messages.hospital) for user_id in staff]
            if not wanted:
                return
            # One row per event and person, so a repeated event changes nothing.
            await session.execute(
                insert(Notification)
                .values(
                    [
                        {
                            "event_id": event.event_id,
                            "user_id": user_id,
                            "incident_id": event.incident_id,
                            "message": message,
                        }
                        for user_id, message in wanted
                    ]
                )
                .on_conflict_do_nothing(index_elements=["event_id", "user_id"])
            )
            await session.commit()

    return notify


async def main() -> None:
    settings = get_settings()
    configure_telemetry(NAME, settings)
    configure_logging(settings.log_level)
    engine = create_async_engine(str(settings.database_url), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    await consume_forever(settings.kafka_servers, NAME, notifier(sessions))


if __name__ == "__main__":
    asyncio.run(main())
