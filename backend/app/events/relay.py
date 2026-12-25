"""Moves saved events from the database to Kafka. Run with: python -m app.events.relay

Every event is delivered at least once. If this program stops between sending and marking,
the event is sent again, so consumers must recognise repeats by event ID.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from aiokafka import AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import KafkaError, TopicAlreadyExistsError
from opentelemetry.trace import SpanKind
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - see that file
from app.core.config import get_settings
from app.core.leader import RELAY, lead_forever
from app.core.logging import configure_logging
from app.core.telemetry import (
    configure_telemetry,
    continue_trace,
    propagator,
    tracer,
)
from app.events.outbox import OutboxEvent
from app.events.schema import DEAD_LETTERS, TOPIC, Event

log = logging.getLogger("app.relay")
BATCH = 200
IDLE_SECONDS = 0.3
TIDY_SECONDS = 3600.0
KEEP_SENT = timedelta(days=7)
PARTITIONS = 6


class Producer(Protocol):
    async def send(self, topic: str, **message: Any) -> Any: ...


async def ensure_topics(servers: str) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=servers)
    await admin.start()
    try:
        for topic in (TOPIC, DEAD_LETTERS):
            # Kept for ever, so analytics can be rebuilt from the first event.
            settings = {"retention.ms": "-1"}
            new = NewTopic(topic, PARTITIONS, replication_factor=1, topic_configs=settings)
            try:
                await admin.create_topics([new])
            except TopicAlreadyExistsError:
                continue
    finally:
        await admin.close()


class Relay:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], producer: Producer) -> None:
        self.sessions = sessions
        self.producer = producer
        self.tidied = 0.0

    async def run_once(self) -> None:
        while await self.send_batch() == BATCH:
            pass  # behind: keep going without a pause
        now = time.monotonic()
        if now - self.tidied >= TIDY_SECONDS:
            self.tidied = now
            await self.forget_old()

    async def send_batch(self) -> int:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.sent_at.is_(None))
                .order_by(OutboxEvent.id)
                .limit(BATCH)
            )
            events = list(rows)
        if not events:
            return 0
        # No transaction is open while waiting for Kafka, however long it takes.
        try:
            waiting = [await self.send(event) for event in events]
            await asyncio.gather(*waiting)
        except (KafkaError, OSError) as error:
            # Nothing is marked, so everything stays saved and is sent again later.
            log.warning("kafka unavailable, events stay in the outbox: %s", type(error).__name__)
            await asyncio.sleep(1)
            return 0
        async with self.sessions() as session:
            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id.in_([event.id for event in events]))
                .values(sent_at=datetime.now(UTC))
                .execution_options(synchronize_session=False)
            )
            await session.commit()
        return len(events)

    async def send(self, event: OutboxEvent) -> Any:
        message = Event(
            event_id=event.event_id,
            type=event.type,
            version=event.version,
            incident_id=event.incident_id,
            occurred_at=event.occurred_at,
            payload=event.payload,
        )
        parent = continue_trace(event.traceparent)
        with tracer.start_as_current_span(f"publish {event.type}", parent, SpanKind.PRODUCER):
            carrier: dict[str, str] = {}
            propagator.inject(carrier)
            return await self.producer.send(
                TOPIC,
                # The same incident always goes to the same partition, which keeps its order.
                key=str(event.incident_id).encode(),
                value=message.model_dump_json(exclude_none=True).encode(),
                headers=[(name, value.encode()) for name, value in carrier.items()],
            )

    async def forget_old(self) -> None:
        async with self.sessions() as session:
            await session.execute(
                delete(OutboxEvent)
                .where(OutboxEvent.sent_at < datetime.now(UTC) - KEEP_SENT)
                .execution_options(synchronize_session=False)
            )
            await session.commit()


async def main() -> None:
    settings = get_settings()
    configure_telemetry("relay", settings)
    configure_logging(settings.log_level)
    # The Kafka library reports each failed reconnect; one warning of ours is enough.
    logging.getLogger("aiokafka").setLevel(logging.CRITICAL)
    engine = create_async_engine(str(settings.database_url), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    while True:
        # "Idempotent" lets Kafka drop a copy when the library itself resends after a timeout.
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_servers,
            enable_idempotence=True,
            linger_ms=5,
            request_timeout_ms=10_000,
        )
        try:
            await ensure_topics(settings.kafka_servers)
            await producer.start()
            break
        except (KafkaError, OSError) as error:
            log.warning("waiting for kafka: %s", type(error).__name__)
            await producer.stop()
            await asyncio.sleep(2)
    await lead_forever(engine, RELAY, Relay(sessions, producer).run_once, IDLE_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
