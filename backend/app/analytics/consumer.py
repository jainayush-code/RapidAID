"""Builds the analytics copy from the event stream. Run with: python -m app.analytics.consumer

The place in the topic is saved in the same transaction as the rows, instead of in Kafka. So
the copy and its place can never disagree, and deleting both rebuilds everything from the
first event: python -m app.analytics.rebuild
"""

import asyncio
import logging
from typing import Any

from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.errors import KafkaError
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - see that file
from app.analytics.models import AnalyticsOffset, TripEvent
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.events.consumer import read
from app.events.schema import TOPIC

log = logging.getLogger("app.analytics")
BATCH = 500


class Analytics:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], consumer: Any) -> None:
        self.sessions = sessions
        self.consumer = consumer
        self.places: dict[TopicPartition, int] = {}

    async def start(self) -> None:
        if not self.consumer.assignment():
            raise KafkaError("the topic does not exist yet")
        await self.follow_saved_places()

    async def follow_saved_places(self) -> None:
        """Go to the saved places. They differ from ours at the start, and after a rebuild."""
        async with self.sessions() as session:
            rows = await session.scalars(select(AnalyticsOffset))
            saved = {row.partition: row.next_offset for row in rows}
        for partition in self.consumer.assignment():
            place = saved.get(partition.partition, 0)
            if self.places.get(partition) != place:
                self.consumer.seek(partition, place)
                self.places[partition] = place

    async def run_once(self, wait_ms: int = 1000) -> int:
        await self.follow_saved_places()
        batches = await self.consumer.getmany(timeout_ms=wait_ms, max_records=BATCH)
        for partition, messages in batches.items():
            await self.save(partition, messages)
        return sum(len(messages) for messages in batches.values())

    async def save(self, partition: TopicPartition, messages: list[Any]) -> None:
        rows = []
        for message in messages:
            try:
                event = read(message)
            except ValidationError:
                # The notifications program puts it in the dead-letter topic. Once is enough.
                log.warning("skipped unreadable event at %s", message.offset)
                continue
            rows.append(
                {
                    "event_id": event.event_id,
                    "incident_id": event.incident_id,
                    "type": event.type.value,
                    "occurred_at": event.occurred_at,
                    "severity": event.payload.severity,
                    "trip_status": event.payload.trip_status,
                }
            )
        place = messages[-1].offset + 1
        async with self.sessions() as session:
            saved = await session.scalar(
                select(AnalyticsOffset.next_offset)
                .where(AnalyticsOffset.partition == partition.partition)
                .with_for_update()
            )
            if (saved or 0) != self.places[partition]:
                return  # a rebuild started while we were reading: begin again
            if rows:
                await session.execute(insert(TripEvent).values(rows).on_conflict_do_nothing())
            await session.execute(
                insert(AnalyticsOffset)
                .values(partition=partition.partition, next_offset=place)
                .on_conflict_do_update(index_elements=["partition"], set_={"next_offset": place})
            )
            await session.commit()
        self.places[partition] = place


def reader(servers: str) -> AIOKafkaConsumer:
    """Without a group, this one program reads every partition and Kafka keeps no place."""
    return AIOKafkaConsumer(
        TOPIC,
        bootstrap_servers=servers,
        group_id=None,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )


async def main() -> None:
    settings = get_settings()
    configure_telemetry("analytics", settings)
    configure_logging(settings.log_level)
    logging.getLogger("aiokafka").setLevel(logging.CRITICAL)
    engine = create_async_engine(str(settings.database_url), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    while True:
        consumer = reader(settings.kafka_servers)
        try:
            await consumer.start()
            analytics = Analytics(sessions, consumer)
            await analytics.start()
            while True:
                await analytics.run_once()
        except (KafkaError, OSError) as error:
            log.warning("waiting for kafka or the database: %s", type(error).__name__)
        except Exception:
            log.exception("analytics stopped, starting again")
        finally:
            await consumer.stop()
        await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
