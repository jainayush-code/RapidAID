import asyncio
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.identity.domain import Role
from tests.conftest import Headers, SignedIn, Sql

URL = "/api/v1/incidents"
SOS: dict[str, Any] = {
    "latitude": 26.91,
    "longitude": 75.79,
    "awake": "no",
    "breathing": "yes",
    "bleeding": "no",
    "kind": "illness",
    "note": "takes blood thinners",
}


def send(
    client: TestClient, who: Headers, key: str | None = None, **changes: Any
) -> httpx2.Response:
    headers = who | {"Idempotency-Key": key or secrets.token_hex(16)}
    return client.post(URL, json=SOS | changes, headers=headers)


def book(sql: Sql, incident_id: int) -> None:
    """Put a unit and a bed on an incident, as dispatch will do."""
    sql("INSERT INTO hospitals (name, latitude, longitude) VALUES ('H', 26.9, 75.8)")
    sql("INSERT INTO bed_inventory SELECT id, 'icu', 3 FROM hospitals")
    sql("""INSERT INTO users (email, password_hash, role) VALUES ('d@example.com', '', 'driver')""")
    sql("""INSERT INTO ambulances (registration, equipment, status, driver_id, latitude,
                                   longitude, last_seen_at)
           SELECT 'A-1', 'basic', 'busy', id, 26.9, 75.8, now() FROM users
           WHERE email = 'd@example.com'""")
    sql(
        """INSERT INTO assignments (incident_id, ambulance_id, offer_expires_at)
           SELECT :id, id, now() + interval '30 s' FROM ambulances""",
        id=incident_id,
    )
    sql(
        """INSERT INTO bed_holds (incident_id, hospital_id, bed_type, expires_at)
           SELECT :id, id, 'icu', now() + interval '15 min' FROM hospitals""",
        id=incident_id,
    )
    sql("UPDATE incidents SET status = 'offered' WHERE id = :id", id=incident_id)


def test_sos_is_saved_and_answered_at_once(client: TestClient, signed_in: SignedIn) -> None:
    response = send(client, signed_in(Role.CALLER))
    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["severity"], body["bed_type"]) == ("requested", 1, "icu")
    assert "note" not in body


def test_simultaneous_retries_create_one_incident(
    client: TestClient, signed_in: SignedIn, sql: Sql
) -> None:
    caller, key = signed_in(Role.CALLER), secrets.token_hex(16)
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda _: send(client, caller, key), range(20)))
    assert {reply.status_code for reply in replies} == {202}
    assert len({reply.json()["id"] for reply in replies}) == 1
    assert sql("SELECT count(*) FROM incidents") == [(1,)]


def test_same_key_with_a_different_request_is_refused(
    client: TestClient, signed_in: SignedIn
) -> None:
    caller, key = signed_in(Role.CALLER), secrets.token_hex(16)
    send(client, caller, key)
    assert send(client, caller, key, latitude=27.0).status_code == 409


def test_two_callers_may_use_the_same_key(client: TestClient, signed_in: SignedIn) -> None:
    key = secrets.token_hex(16)
    first, second = (send(client, signed_in(Role.CALLER), key).json()["id"] for _ in range(2))
    assert first != second


def test_limit_stops_floods_but_never_a_retry(client: TestClient, signed_in: SignedIn) -> None:
    caller, key = signed_in(Role.CALLER), secrets.token_hex(16)
    codes = [send(client, caller, key if n == 0 else None).status_code for n in range(6)]
    assert codes == [202] * 5 + [429]
    assert send(client, caller, key).status_code == 202
    # A refused request leaves nothing behind.
    assert len(client.get(URL, headers=caller).json()["items"]) == 5


def test_sos_works_without_redis(client: TestClient, signed_in: SignedIn) -> None:
    client.app.state.limiter.redis = Redis.from_url("redis://127.0.0.1:1")  # type: ignore[attr-defined]
    caller = signed_in(Role.CALLER)
    assert [send(client, caller).status_code for _ in range(7)] == [202] * 7
    guess = {"email": "a@example.com", "password": "guess"}
    codes = [client.post("/api/v1/auth/login", json=guess).status_code for _ in range(11)]
    assert codes[-1] == 429  # sign-in stays limited


def test_callers_cannot_see_or_cancel_each_other(client: TestClient, signed_in: SignedIn) -> None:
    owner, stranger = signed_in(Role.CALLER), signed_in(Role.CALLER)
    url = f"{URL}/{send(client, owner).json()['id']}"
    assert client.get(url, headers=owner).status_code == 200
    assert client.get(url, headers=stranger).status_code == 404
    assert client.post(f"{url}/cancel", headers=stranger).status_code == 404
    assert client.get(URL, headers=stranger).json()["items"] == []
    assert client.get(url, headers=signed_in(Role.DISPATCHER)).status_code == 200


def test_list_pages_do_not_overlap(client: TestClient, signed_in: SignedIn) -> None:
    caller = signed_in(Role.CALLER)
    ids = [send(client, caller).json()["id"] for _ in range(3)]
    first = client.get(URL, params={"limit": 2}, headers=caller).json()
    rest = client.get(
        URL, params={"limit": 2, "before": first["next_cursor"]}, headers=caller
    ).json()
    assert [i["id"] for i in first["items"] + rest["items"]] == ids[::-1]
    assert rest["next_cursor"] is None


def test_cancel_gives_back_the_unit_and_the_bed(
    client: TestClient, signed_in: SignedIn, sql: Sql
) -> None:
    caller = signed_in(Role.CALLER)
    incident = send(client, caller).json()["id"]
    book(sql, incident)
    before = client.get(f"{URL}/{incident}", headers=caller).json()
    assert (before["unit"], before["hospital"]) == ("A-1", "H")

    assert client.post(f"{URL}/{incident}/cancel", headers=caller).json()["status"] == "cancelled"
    assert sql("SELECT status FROM ambulances") == [("available",)]
    assert sql("SELECT available FROM bed_inventory") == [(4,)]
    assert sql("SELECT status FROM bed_holds") == [("released",)]

    assert client.post(f"{URL}/{incident}/cancel", headers=caller).status_code == 409
    assert sql("SELECT available FROM bed_inventory") == [(4,)]  # not given back twice


@pytest.mark.parametrize("status", ["to_hospital", "completed"])
def test_too_late_to_cancel(client: TestClient, signed_in: SignedIn, sql: Sql, status: str) -> None:
    caller = signed_in(Role.CALLER)
    incident = send(client, caller).json()["id"]
    sql("UPDATE incidents SET status = :status", status=status)
    response = client.post(f"{URL}/{incident}/cancel", headers=caller)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "move_not_allowed"


def test_note_is_encrypted_and_reads_are_audited(
    client: TestClient, signed_in: SignedIn, sql: Sql
) -> None:
    caller = signed_in(Role.CALLER)
    incident = send(client, caller).json()["id"]
    [(stored,)] = sql("SELECT note FROM incidents")
    assert "blood" not in stored

    url = f"{URL}/{incident}/note"
    assert client.get(url, headers=caller).json() == {"note": SOS["note"]}
    assert sql("SELECT count(*) FROM audit_log") == [(0,)]
    assert client.get(url, headers=signed_in(Role.DISPATCHER)).status_code == 200
    assert sql("SELECT action, target FROM audit_log") == [("note.read", f"incident {incident}")]


def test_only_the_treating_hospital_reads_the_note(
    client: TestClient, signed_in: SignedIn, sql: Sql
) -> None:
    incident = send(client, signed_in(Role.CALLER)).json()["id"]
    book(sql, incident)
    sql("INSERT INTO hospitals (name, latitude, longitude) VALUES ('Other', 26.9, 75.8)")
    ids = dict(sql("SELECT name, id FROM hospitals"))
    url = f"{URL}/{incident}/note"
    assert client.get(url, headers=signed_in(Role.HOSPITAL, ids["H"])).status_code == 200
    for outsider in (
        signed_in(Role.HOSPITAL, ids["Other"]),
        signed_in(Role.DRIVER),
        signed_in(Role.ADMIN),
        signed_in(Role.CALLER),
    ):
        assert client.get(url, headers=outsider).status_code == 404


def test_a_busy_service_says_so_quickly(client: TestClient, signed_in: SignedIn) -> None:
    """With every database connection in use, a caller gets a clear answer, not a long wait."""
    engine = client.app.state.engine  # type: ignore[attr-defined]
    engine.pool._timeout = 0.2
    caller = signed_in(Role.CALLER)

    async def with_all_connections_in_use() -> int:
        held = [await engine.connect() for _ in range(15)]
        try:
            reply = await asyncio.to_thread(client.get, "/api/v1/incidents", headers=caller)
            return int(reply.status_code)
        finally:
            for connection in held:
                await connection.close()

    assert client.portal
    assert client.portal.call(with_all_connections_in_use) == 503
    assert client.get("/api/v1/incidents", headers=caller).status_code == 200
