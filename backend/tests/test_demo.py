import asyncio
import secrets

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import demo
from app.demo import step_towards
from app.dispatch.travel import estimate
from app.identity.domain import Role
from app.seed import seed
from tests.city import CALM
from tests.conftest import SignedIn

SHARED = "a shared demo password"
OWN = "only the administrator knows this"


@pytest.fixture
def public(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    monkeypatch.setattr(settings, "demo_password", SecretStr(SHARED))
    return client


def send_note(client: TestClient, caller: dict[str, str]) -> object:
    sos = {"latitude": 26.9, "longitude": 75.8, **CALM, "note": "something private"}
    headers = caller | {"Idempotency-Key": secrets.token_hex(16)}
    incident = client.post("/api/v1/incidents", json=sos, headers=headers).json()
    return client.get(f"/api/v1/incidents/{incident['id']}/note", headers=caller).json()["note"]


def test_only_a_public_demo_shows_a_password(client: TestClient) -> None:
    assert client.get("/api/v1/auth/demo").json() == {"password": None}


def test_a_public_demo_shows_it_but_never_opens_the_admin_account(public: TestClient) -> None:
    async def add() -> None:
        async with public.app.state.sessions() as session:  # type: ignore[attr-defined]
            await seed(session, SHARED, admin_password=OWN)

    assert public.portal
    public.portal.call(add)
    assert public.get("/api/v1/auth/demo").json() == {"password": SHARED}

    def sign_in(name: str, password: str) -> int:
        body = {"email": f"{name}@example.com", "password": password}
        return public.post("/api/v1/auth/login", json=body).status_code

    assert [sign_in(n, SHARED) for n in ("dispatcher", "driver20", "hospital4")] == [200] * 3
    assert sign_in("admin", SHARED) == 401
    assert sign_in("admin", OWN) == 200


def test_a_public_demo_does_not_keep_notes(public: TestClient, signed_in: SignedIn) -> None:
    assert send_note(public, signed_in(Role.CALLER)) == "Notes are not kept in the public demo."


def test_notes_are_kept_otherwise(client: TestClient, signed_in: SignedIn) -> None:
    assert send_note(client, signed_in(Role.CALLER)) == "something private"


def test_demo_units_move_steadily_and_stop_at_the_goal() -> None:
    place, goal = (26.91, 75.79), (26.93, 75.81)
    left = [estimate(place, goal)]
    while place != goal:
        place = step_towards(place, goal, 2)
        left.append(estimate(place, goal))
        assert len(left) < 1000
    assert left == sorted(left, reverse=True) and left[-1] == 0
    assert step_towards(goal, goal, 2) == goal


def test_demo_accounts_keep_their_sign_in_and_back_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    logins, naps = [], []

    def answer(request: httpx2.Request) -> httpx2.Response:
        logins.append(request.url.path)
        return httpx2.Response(200, json={"access_token": "t"})

    async def nap(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) > 12:
            raise asyncio.CancelledError

    async def go() -> None:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
            person = demo.Person(http, "driver1")

            async def shift() -> None:
                await person.sign_in()
                raise ConnectionError

            with pytest.raises(asyncio.CancelledError):
                await demo.forever("driver1", shift)

    monkeypatch.setattr("asyncio.sleep", nap)
    asyncio.run(go())
    assert len(logins) == 1
    assert all(5 <= nap <= 10 for nap in naps[1:2])
    assert all(150 <= nap <= 300 for nap in naps[-4:])
