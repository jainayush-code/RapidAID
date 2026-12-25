"""Shared by programs that react to events: retries, and setting aside bad messages.

Two kinds of failure need opposite treatment. If the database is down, every message would
fail, so wait for as long as it takes. If one message is bad, waiting never helps, so put it
in the dead-letter topic and go on.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.errors import KafkaError
from opentelemetry.trace import SpanKind
from pydantic import ValidationError

from app.core.db import is_outage
from app.core.telemetry import continue_trace, dead_letters, event_delay_seconds, tracer
from app.events.schema import DEAD_LETTERS, TOPIC, Event

log = logging.getLogger("app.consumer")
ATTEMPTS = 5
FIRST_WAIT = 0.5
LONGEST_WAIT = 30.0

Handler = Callable[[Event], Awaitable[None]]
SetAside = Callable[[Any, str], Awaitable[None]]


def read(message: Any) -> Event:
    return Event.model_validate_json(message.value)


def trace_of(message: Any) -> str | None:
    return next((v.decode() for name, v in message.headers if name == "traceparent"), None)


async def process(
    message: Any,
    handle: Handler,
    set_aside: SetAside,
    name: str,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Returns once the message is dealt with, one way or the other."""
    try:
        event = read(message)
    except ValidationError as error:
        # The field names only: the content may be anything.
        fields = ", ".join(".".join(map(str, e["loc"])) or "message" for e in error.errors())
        await set_aside(message, f"unreadable: {fields}")
        return

    failures = 0
    wait = FIRST_WAIT
    parent = continue_trace(trace_of(message))
    with tracer.start_as_current_span(f"{name} {event.type}", parent, SpanKind.CONSUMER):
        while True:
            try:
                await handle(event)
                break
            except Exception as error:
                if is_outage(error):
                    log.warning("database unavailable, waiting: %s", type(error).__name__)
                else:
                    failures += 1
                    if failures >= ATTEMPTS:
                        log.exception("event %s failed %s times", event.event_id, failures)
                        await set_aside(message, f"failed: {type(error).__name__}")
                        return
                    log.warning("event %s failed, trying again", event.event_id)
            await sleep(wait)
            wait = min(wait * 2, LONGEST_WAIT)
    delay = (datetime.now(UTC) - event.occurred_at).total_seconds()
    event_delay_seconds.record(max(0.0, delay), {"consumer": name})


async def consume(servers: str, name: str, handle: Handler) -> None:
    """Runs until Kafka fails. The place in the topic is saved only after the work is."""
    consumer = AIOKafkaConsumer(
        TOPIC,
        bootstrap_servers=servers,
        group_id=name,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    producer = AIOKafkaProducer(bootstrap_servers=servers, enable_idempotence=True)

    async def set_aside(message: Any, reason: str) -> None:
        about = {
            "reason": reason,
            "consumer": name,
            "partition": message.partition,
            "offset": message.offset,
        }
        headers = [*message.headers, ("dead-letter", json.dumps(about).encode())]
        await producer.send_and_wait(
            DEAD_LETTERS, key=message.key, value=message.value, headers=headers
        )
        dead_letters.add(1, {"consumer": name})
        log.error("event set aside", extra={"fields": about})

    try:
        await producer.start()
        await consumer.start()
        async for message in consumer:
            await process(message, handle, set_aside, name)
            await consumer.commit()
    finally:
        await consumer.stop()
        await producer.stop()


async def consume_forever(servers: str, name: str, handle: Handler) -> None:
    logging.getLogger("aiokafka").setLevel(logging.CRITICAL)
    while True:
        try:
            await consume(servers, name, handle)
        except (KafkaError, OSError) as error:
            log.warning("waiting for kafka: %s", type(error).__name__)
        except Exception:
            log.exception("consumer stopped, starting again")
        await asyncio.sleep(2)
