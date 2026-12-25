from fastapi.testclient import TestClient

from app.identity.domain import Role
from tests.conftest import PASSWORD, SignedIn, Sql

AUTH = "/api/v1/auth"
PERSON = {"email": "Asha@Example.com", "password": PASSWORD}


def sign_in(client: TestClient) -> str:
    client.post(f"{AUTH}/register", json=PERSON)
    assert client.post(f"{AUTH}/login", json=PERSON).status_code == 200
    return client.cookies["refresh_token"]


def refresh_with(client: TestClient, token: str) -> int:
    client.cookies.clear()
    return client.post(f"{AUTH}/refresh", headers={"Cookie": f"refresh_token={token}"}).status_code


def test_sign_up_ignores_a_requested_role(client: TestClient) -> None:
    response = client.post(f"{AUTH}/register", json=PERSON | {"role": "admin"})
    assert response.status_code == 201
    assert response.json()["role"] == "caller"


def test_email_is_unique_whatever_its_case(client: TestClient) -> None:
    client.post(f"{AUTH}/register", json=PERSON)
    again = client.post(f"{AUTH}/register", json=PERSON | {"email": "asha@example.com"})
    assert again.status_code == 409


def test_login_gives_a_working_token_and_a_protected_cookie(client: TestClient) -> None:
    client.post(f"{AUTH}/register", json=PERSON)
    response = client.post(f"{AUTH}/login", json=PERSON)
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert client.get(f"{AUTH}/me", headers=headers).json()["email"] == "asha@example.com"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_wrong_password_and_unknown_email_look_the_same(client: TestClient) -> None:
    client.post(f"{AUTH}/register", json=PERSON)
    wrong = client.post(f"{AUTH}/login", json=PERSON | {"password": "not the password"})
    unknown = client.post(f"{AUTH}/login", json=PERSON | {"email": "nobody@example.com"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_password_guessing_is_stopped(client: TestClient) -> None:
    guess = PERSON | {"password": "guess"}
    codes = [client.post(f"{AUTH}/login", json=guess).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_reusing_an_old_refresh_token_ends_the_session(client: TestClient, sql: Sql) -> None:
    old = sign_in(client)
    assert client.post(f"{AUTH}/refresh").status_code == 200
    new = client.cookies["refresh_token"]
    assert new != old
    assert refresh_with(client, old) == 401
    assert refresh_with(client, new) == 401  # the thief and the owner both lose it
    assert sql("SELECT action FROM audit_log") == [("session.token_reused",)]


def test_refresh_token_is_stored_only_as_a_hash(client: TestClient, sql: Sql) -> None:
    token = sign_in(client)
    [(stored,)] = sql("SELECT token_hash FROM refresh_tokens")
    assert stored != token


def test_logout_ends_the_session(client: TestClient, sql: Sql) -> None:
    token = sign_in(client)
    assert client.post(f"{AUTH}/logout").status_code == 204
    assert refresh_with(client, token) == 401
    assert sql("SELECT count(*) FROM audit_log") == [(0,)]  # an old tab is not a thief


def test_bad_tokens_are_refused(client: TestClient) -> None:
    for headers in ({}, {"Authorization": "Bearer nonsense"}):
        assert client.get(f"{AUTH}/me", headers=headers).status_code == 401


def test_only_admins_reach_admin_routes(client: TestClient, signed_in: SignedIn) -> None:
    for role in (Role.CALLER, Role.DRIVER, Role.DISPATCHER):
        assert client.get("/api/v1/admin/users", headers=signed_in(role)).status_code == 403
    assert client.get("/api/v1/admin/users", headers=signed_in(Role.ADMIN)).status_code == 200
