"""Events: saved with the change, sent at least once, and handled once."""

import asyncio
import json
import secrets
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.errors import KafkaConnectionError
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text

from app.analytics.consumer import Analytics, reader
from app.analytics.rebuild import rebuild
from app.events import redrive
from app.events.consumer import ATTEMPTS, consume, process
from app.events.relay import Relay, ensure_topics
from app.events.schema import DEAD_LETTERS, TOPIC, Event, EventType, Payload
from app.hospitals.domain import BedType
from app.identity.domain import Role
from app.incidents.domain import Kind, TripStatus
from app.notifications.consumer import notifier
from app.notifications.domain import messages_for
from tests.city import CALM, LATITUDE, LONGITUDE, City
from tests.conftest import Headers, SignedIn, Sql

SECRET = "allergic to penicillin"  # noqa: S105 - a medical note, not a password


def sessions(city: City) -> Any:
    return city.booker.sessions


def as_caller(city: City, caller: Headers, **extra: str) -> int:
    headers = caller | {"Idempotency-Key": secrets.token_hex(16)} | extra
    body = {"latitude": LATITUDE, "longitude": LONGITUDE, "note": SECRET, **CALM}
    response = city.client.post("/api/v1/incidents", json=body, headers=headers)
    assert response.status_code == 202
    return int(response.json()["id"])


def saved(sql: Sql) -> list[str]:
    return [kind for (kind,) in sql("SELECT type FROM outbox_events ORDER BY id")]


def event(kind: EventType = EventType.ASSIGNMENT_ACCEPTED, **payload: Any) -> Event:
    data = {"caller_id": 1, "severity": 1, "kind": Kind.CHEST_PAIN, "bed_type": BedType.ICU}
    return Event(
        event_id=uuid4(),
        type=kind,
        version=1,
        incident_id=5,
        occurred_at=datetime.now(UTC),
        payload=Payload.model_validate(data | payload),
    )


def message(value: bytes | Event) -> Any:
    raw = value if isinstance(value, bytes) else value.model_dump_json().encode()
    return SimpleNamespace(value=raw, key=b"5", headers=(), partition=0, offset=0)


class FakeKafka:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.down = False

    async def send(self, topic: str, **sent: Any) -> Any:
        if self.down:
            raise KafkaConnectionError
        self.sent.append(sent)
        return asyncio.sleep(0)


# Saving


def test_every_step_of_a_trip_is_saved_in_order(city: City, sql: Sql, signed_in: SignedIn) -> None:
    city.add_unit("first")
    city.add_unit("second", north=0.05)
    city.add_hospital("H", beds=1)
    as_caller(city, signed_in(Role.CALLER))
    city.dispatch()
    assert city.act("first", "reject") == 204
    city.dispatch()
    city.on_the_way("second", "arrive", "depart", "complete")
    assert saved(sql) == [
        "incident.requested",
        "offer.created",
        "bed.held",
        "offer.rejected",
        "offer.created",
        "assignment.accepted",
        "trip.advanced",
        "trip.advanced",
        "incident.completed",
    ]
    everything = json.dumps([payload for (payload,) in sql("SELECT payload FROM outbox_events")])
    for private in (SECRET, "example.com", str(LATITUDE), str(LONGITUDE)):
        assert private not in everything


def test_trouble_is_saved_too(city: City, sql: Sql) -> None:
    city.add_unit("A-1")
    city.add_hospital("H", beds=1, bed="icu")
    incident = city.sos(breathing="no")
    city.dispatch()
    city.sql("UPDATE assignments SET offer_expires_at = now()")
    city.sql("UPDATE incidents SET waiting_since = now() - interval '61 s'")
    city.dispatch()
    city.dispatch()  # must not escalate twice
    city.client.post(f"/api/v1/incidents/{incident}/cancel", headers=city.staff)
    assert saved(sql)[3:] == [
        "offer.expired",
        "incident.escalated",
        "incident.cancelled",
        "bed.released",
    ]


def test_a_refused_change_leaves_no_event(city: City, sql: Sql, signed_in: SignedIn) -> None:
    caller = signed_in(Role.CALLER)
    incident = as_caller(city, caller)
    for _ in range(4):
        as_caller(city, caller)
    headers = caller | {"Idempotency-Key": secrets.token_hex(16)}
    body = {"latitude": 1, "longitude": 1, **CALM}
    assert city.client.post("/api/v1/incidents", json=body, headers=headers).status_code == 429
    url = f"/api/v1/incidents/{incident}/cancel"
    assert city.client.post(url, headers=caller).status_code == 200
    assert city.client.post(url, headers=caller).status_code == 409
    assert saved(sql) == ["incident.requested"] * 5 + ["incident.cancelled"]


# Sending


def test_relay_sends_in_order_and_keeps_events_while_kafka_is_down(city: City, sql: Sql) -> None:
    kafka = FakeKafka()
    relay = Relay(sessions(city), kafka)
    incident = city.sos()
    kafka.down = True
    city.call(relay.run_once)
    assert sql("SELECT count(*) FROM outbox_events WHERE sent_at IS NULL") == [(1,)]
    city.client.post(f"/api/v1/incidents/{incident}/cancel", headers=city.staff)
    kafka.down = False
    city.call(relay.run_once)
    assert sql("SELECT count(*) FROM outbox_events WHERE sent_at IS NULL") == [(0,)]
    types = [json.loads(sent["value"])["type"] for sent in kafka.sent]
    assert types == ["incident.requested", "incident.cancelled"]
    assert {sent["key"] for sent in kafka.sent} == {str(incident).encode()}
    city.call(relay.run_once)
    assert len(kafka.sent) == 2  # marked, so not sent again

    sql("UPDATE outbox_events SET sent_at = now() - interval '8 days'")
    city.call(relay.forget_old)
    assert saved(sql) == []


def test_backlog_is_measured_without_the_relay(
    city: City, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stuck relay cannot report itself, so the dispatcher does."""
    seen: dict[str, float] = {}
    for name in ("unsent_events", "unsent_seconds"):
        gauge = SimpleNamespace(set=lambda value, name=name: seen.update({name: value}))
        monkeypatch.setattr(f"app.dispatch.worker.{name}", gauge)
    city.dispatch()
    assert seen == {"unsent_events": 0, "unsent_seconds": 0}
    city.sos()
    city.sql("UPDATE outbox_events SET occurred_at = now() - interval '90 s'")
    city.dispatch()
    assert seen["unsent_events"] == 1
    assert seen["unsent_seconds"] >= 90


# Handling


def handle_with(failures: list[Exception], value: bytes | Event) -> tuple[int, list[float], Any]:
    calls = 0
    waits: list[float] = []
    aside: list[str] = []

    async def handler(_: Event) -> None:
        nonlocal calls
        calls += 1
        if failures:
            raise failures.pop(0)

    async def set_aside(_: Any, reason: str) -> None:
        aside.append(reason)

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    asyncio.run(process(message(value), handler, set_aside, "test", sleep))
    return calls, waits, aside


def test_a_failing_event_is_retried_then_set_aside() -> None:
    assert handle_with([ValueError()] * 2, event()) == (3, [0.5, 1.0], [])
    calls, _, aside = handle_with([ValueError()] * 99, event())
    assert (calls, aside) == (ATTEMPTS, ["failed: ValueError"])


def test_an_outage_is_waited_out_and_never_set_aside() -> None:
    calls, waits, aside = handle_with([ConnectionRefusedError()] * 50, event())
    assert (calls, aside) == (51, [])
    assert max(waits) == 30


@pytest.mark.parametrize("value", [b"not json", b'{"type": "incident.requested"}', b""])
def test_unreadable_events_are_set_aside_at_once(value: bytes) -> None:
    calls, waits, [reason] = handle_with([], value)
    assert (calls, waits) == (0, [])
    assert reason.startswith("unreadable")


def test_who_is_told_what() -> None:
    held = messages_for(event(EventType.BED_HELD, hospital_id=1))
    assert (held.caller, held.hospital) == (None, "P1 patient, chest pain. ICU bed held.")
    accepted = messages_for(event(unit="A-1"))
    assert (accepted.caller, accepted.hospital) == ("Ambulance A-1 is on the way.", None)
    leaving = messages_for(event(EventType.TRIP_ADVANCED, trip_status=TripStatus.TO_HOSPITAL))
    assert leaving.caller and leaving.hospital
    assert messages_for(event(EventType.OFFER_CREATED)) == messages_for(
        event(EventType.INCIDENT_ESCALATED)
    )


def test_a_repeated_event_notifies_once_and_only_the_right_people(
    city: City, sql: Sql, signed_in: SignedIn
) -> None:
    hospital, other = city.add_hospital("H", beds=1), city.add_hospital("Other", beds=1)
    caller, stranger = signed_in(Role.CALLER), signed_in(Role.CALLER)
    staff, outsider = signed_in(Role.HOSPITAL, hospital), signed_in(Role.HOSPITAL, other)
    me = city.client.get("/api/v1/auth/me", headers=caller).json()["id"]
    happened = event(EventType.INCIDENT_COMPLETED, caller_id=me, hospital_id=hospital)
    notify = notifier(sessions(city))
    for _ in range(3):
        city.call(notify, happened)

    def inbox(who: Headers) -> dict[str, Any]:
        found: dict[str, Any] = city.client.get("/api/v1/notifications", headers=who).json()
        return found

    assert [item["message"] for item in inbox(caller)["items"]] == ["Arrived at hospital."]
    assert inbox(staff)["unread"] == 1
    assert inbox(stranger)["items"] == inbox(outsider)["items"] == []

    newest = inbox(caller)["items"][0]["id"]
    later = event(EventType.INCIDENT_CANCELLED, caller_id=me)
    city.call(notify, later)
    url = "/api/v1/notifications/read"
    assert city.client.post(url, json={"id": newest}, headers=caller).status_code == 204
    assert inbox(caller)["unread"] == 1  # the one that arrived meanwhile
    assert inbox(staff)["unread"] == 1  # someone else's reading changes nothing


# With a real Kafka


def test_from_trip_to_notifications_and_reports(
    city: City, sql: Sql, signed_in: SignedIn, kafka: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    caller = signed_in(Role.CALLER)
    city.add_unit("A-1")
    hospital = city.add_hospital("H", beds=1)
    signed_in(Role.HOSPITAL, hospital)
    as_caller(city, caller)
    city.dispatch()
    city.on_the_way("A-1", "arrive", "depart", "complete")
    reports = "/api/v1/analytics/response-times"

    async def go() -> None:
        await ensure_topics(kafka)
        await ensure_topics(kafka)  # every start of the relay does this again
        producer = AIOKafkaProducer(bootstrap_servers=kafka, enable_idempotence=True)
        await producer.start()
        relay = Relay(sessions(city), producer)
        await relay.run_once()
        # As if the relay had stopped after sending and before marking.
        async with sessions(city)() as session:
            await session.execute(text("UPDATE outbox_events SET sent_at = NULL"))
            await session.commit()
        await relay.run_once()
        await producer.send_and_wait(TOPIC, key=b"1", value=b"rubbish")
        await producer.stop()

        reader = asyncio.create_task(consume(kafka, "notifications", notifier(sessions(city))))
        for _ in range(100):
            await asyncio.sleep(0.2)
            async with sessions(city)() as session:
                done = await session.scalar(
                    text("SELECT count(*) FROM notifications WHERE message LIKE '%handed over%'")
                )
            if done:
                break
        await asyncio.sleep(2)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)

        letters = AIOKafkaConsumer(
            DEAD_LETTERS, bootstrap_servers=kafka, auto_offset_reset="earliest"
        )
        await letters.start()
        letter = await asyncio.wait_for(letters.getone(), 10)
        await letters.stop()
        assert letter.value == b"rubbish"
        assert json.loads(dict(letter.headers)["dead-letter"])["reason"].startswith("unreadable")
        assert await redrive.redrive(kafka) == 1
        assert await redrive.redrive(kafka) == 0  # remembers what it put back

    city.call(go)
    assert sql(
        """SELECT role, count(*) FROM notifications JOIN users ON users.id = user_id
           GROUP BY role ORDER BY role"""
    ) == [("caller", 4), ("hospital", 3)]

    async def read_all(wipe: bool) -> None:
        consumer = reader(kafka)
        await consumer.start()
        analytics = Analytics(sessions(city), consumer)
        await analytics.start()
        for _ in range(5):
            await analytics.run_once(500)
        if wipe:  # while the program is running
            async with sessions(city)() as session:
                await rebuild(session)
            for _ in range(5):
                await analytics.run_once(500)
        await consumer.stop()

    city.call(read_all, False)
    count = "SELECT count(*), count(DISTINCT event_id) FROM trip_events"
    first = sql(count)
    [(emitted,)] = sql("SELECT count(*) FROM outbox_events")
    assert first == [(emitted, emitted)]
    before = city.client.get(reports, headers=city.staff).json()
    assert before["offers"] == {"accepted": 1, "rejected": 0, "expired": 0}
    [times] = before["severities"]
    assert times["incidents"] == 1
    assert 0 <= times["first_offer"]["median"] <= times["accepted"]["median"]

    sql("UPDATE trip_events SET severity = 4")  # damage that only a rebuild can repair
    city.call(read_all, True)
    assert sql(count) == first
    assert city.client.get(reports, headers=city.staff).json() == before
    assert city.client.get(reports, headers=caller).status_code == 403


def test_reports_work_with_no_data(client: TestClient, signed_in: SignedIn) -> None:
    url = "/api/v1/analytics/response-times"
    assert client.get(url, headers=signed_in(Role.ADMIN)).json()["severities"] == []


# Tracing


def test_one_trace_from_the_click_to_the_notification(
    city: City, sql: Sql, signed_in: SignedIn
) -> None:
    exporter = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    assert isinstance(provider, TracerProvider)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    clicked = secrets.token_hex(16)
    city.add_unit("A-1")
    city.add_hospital("H", beds=1)
    as_caller(city, signed_in(Role.CALLER), traceparent=f"00-{clicked}-0123456789abcdef-01")
    city.dispatch()
    kafka = FakeKafka()
    city.call(Relay(sessions(city), kafka).run_once)

    async def ignore(*_: Any) -> None: ...

    async def consume_all() -> None:
        for sent in kafka.sent:
            received = SimpleNamespace(**sent, partition=0, offset=0)
            await process(received, notifier(sessions(city)), ignore, "notifications")

    city.call(consume_all)
    names = {
        span.name
        for span in exporter.get_finished_spans()
        if span.context and format(span.context.trace_id, "032x") == clicked
    }
    assert {
        "POST /api/v1/incidents",
        "book a unit",
        "ask for road times",
        "booking transaction",
        "publish offer.created",
        "notifications offer.created",
    } <= names
