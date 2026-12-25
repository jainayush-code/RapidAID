"""Puts dead letters back in the main topic, after the cause has been fixed.

Run with: python -m app.events.redrive
Safe to repeat: consumers ignore events they have already handled.
"""

import asyncio

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from app.core.config import get_settings
from app.events.schema import DEAD_LETTERS, TOPIC


async def redrive(servers: str) -> int:
    consumer = AIOKafkaConsumer(
        DEAD_LETTERS,
        bootstrap_servers=servers,
        group_id="redrive",  # remembers what was already put back
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    producer = AIOKafkaProducer(bootstrap_servers=servers, enable_idempotence=True)
    moved = 0
    await producer.start()
    await consumer.start()
    try:
        while batches := await consumer.getmany(timeout_ms=5000):
            for messages in batches.values():
                for message in messages:
                    headers = [h for h in message.headers if h[0] != "dead-letter"]
                    await producer.send_and_wait(
                        TOPIC, key=message.key, value=message.value, headers=headers
                    )
                    moved += 1
            await consumer.commit()
    finally:
        await consumer.stop()
        await producer.stop()
    return moved


if __name__ == "__main__":
    print(f"{asyncio.run(redrive(get_settings().kafka_servers))} event(s) put back")
