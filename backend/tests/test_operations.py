"""Hospital, driver and admin routes, and the demo city."""

from fastapi.testclient import TestClient

from app.identity.domain import Role
from app.seed import UNITS, seed
from tests.conftest import PASSWORD, SignedIn, Sql

ADMIN = "/api/v1/admin"
MINE = "/api/v1/ambulances/mine"
PLACE = {"latitude": 26.9, "longitude": 75.8}


def test_admin_sets_up_a_hospital_and_a_unit(client: TestClient, signed_in: SignedIn) -> None:
    admin = signed_in(Role.ADMIN)
    hospital = client.post(f"{ADMIN}/hospitals", json={"name": "H", **PLACE}, headers=admin).json()
    staff = {"email": "s@example.com", "password": PASSWORD, "role": "hospital"}
    assert client.post(f"{ADMIN}/users", json=staff, headers=admin).status_code == 422
    staff_ok = staff | {"hospital_id": hospital["id"]}
    created = client.post(f"{ADMIN}/users", json=staff_ok, headers=admin)
    assert created.status_code == 201

    unit = {"registration": "A-1", "equipment": "basic", "driver_id": created.json()["id"]}
    assert client.post(f"{ADMIN}/ambulances", json=unit, headers=admin).status_code == 409
    driver = {"email": "d@example.com", "password": PASSWORD, "role": "driver"}
    unit["driver_id"] = client.post(f"{ADMIN}/users", json=driver, headers=admin).json()["id"]
    assert client.post(f"{ADMIN}/ambulances", json=unit, headers=admin).status_code == 201

    log = client.get(f"{ADMIN}/audit-log", headers=admin).json()
    assert [entry["action"] for entry in log] == [
        "ambulance.created",
        "user.created",
        "user.created",
        "hospital.created",
    ]


def test_hospital_staff_manage_only_their_own_beds(
    client: TestClient, signed_in: SignedIn, sql: Sql
) -> None:
    [(own,), (other,)] = sql(
        """INSERT INTO hospitals (name, latitude, longitude)
           VALUES ('Own', 26.9, 75.8), ('Other', 26.9, 75.8) RETURNING id"""
    )
    staff = signed_in(Role.HOSPITAL, own)
    beds = f"/api/v1/hospitals/{own}/beds"
    for count in (5, 2):
        assert client.put(f"{beds}/icu", json={"available": count}, headers=staff).is_success
    assert client.get(beds, headers=staff).json() == {"icu": 2}
    assert client.put(f"{beds}/icu", json={"available": -1}, headers=staff).status_code == 422
    theirs = f"/api/v1/hospitals/{other}/beds/icu"
    assert client.put(theirs, json={"available": 9}, headers=staff).status_code == 404


def test_driver_shift(client: TestClient, signed_in: SignedIn, sql: Sql) -> None:
    driver = signed_in(Role.DRIVER)
    assert client.get(MINE, headers=driver).status_code == 404
    sql("""INSERT INTO ambulances (registration, equipment, driver_id)
           SELECT 'A-1', 'basic', id FROM users""")
    online = client.patch(MINE, json={"online": True, **PLACE}, headers=driver)
    assert online.json()["status"] == "available"
    sql("UPDATE ambulances SET status = 'busy'")
    assert client.patch(MINE, json={"online": False, **PLACE}, headers=driver).status_code == 409


def test_demo_city_is_added_once_and_can_sign_in(client: TestClient, sql: Sql) -> None:
    async def add() -> bool:
        async with client.app.state.sessions() as session:  # type: ignore[attr-defined]
            return await seed(session, PASSWORD)

    assert client.portal
    assert client.portal.call(add) is True
    assert client.portal.call(add) is False
    assert sql("SELECT count(*) FROM ambulances WHERE status = 'available'") == [(UNITS,)]
    for name in ("caller", "driver1", "hospital", "dispatcher", "admin"):
        person = {"email": f"{name}@example.com", "password": PASSWORD}
        assert client.post("/api/v1/auth/login", json=person).status_code == 200
