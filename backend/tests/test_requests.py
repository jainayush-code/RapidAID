import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import JsonFormatter, trace_id
from app.main import create_app

# Nothing listens on port 1, so both services look down.
UNREACHABLE = Settings.model_validate(
    {
        "environment": "test",
        "database_url": "postgresql+asyncpg://u:p@127.0.0.1:1/db",
        "redis_url": "redis://127.0.0.1:1",
    }
)
GIVEN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(UNREACHABLE)

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("secret detail")

    @app.get("/number/{value}")
    async def number(value: int) -> int:
        return value

    with TestClient(app) as test_client:
        yield test_client


def test_live_needs_no_other_service(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "ok"}


def test_not_ready_without_a_database(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down", "redis": "down"}


def test_valid_trace_id_is_kept(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Trace-Id": GIVEN})
    assert response.headers["X-Trace-Id"] == GIVEN


def test_malformed_trace_id_is_replaced(client: TestClient) -> None:
    returned = client.get("/health/live", headers={"X-Trace-Id": "<script>"}).headers["X-Trace-Id"]
    assert len(returned) == 32
    assert returned != "<script>"


def test_errors_share_one_shape(client: TestClient) -> None:
    missing = client.get("/nothing-here", headers={"X-Trace-Id": GIVEN})
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {"code": "not_found", "message": "Not Found", "trace_id": GIVEN}
    }


def test_invalid_input_is_not_repeated_back(client: TestClient) -> None:
    response = client.get("/number/private-text")
    assert response.status_code == 422
    assert "path.value" in response.json()["error"]["message"]
    assert "private-text" not in response.text


def test_crash_hides_details_but_keeps_trace(client: TestClient) -> None:
    response = client.get("/crash", headers={"X-Trace-Id": GIVEN})
    assert response.status_code == 500
    assert response.json()["error"]["trace_id"] == GIVEN
    assert response.headers["X-Trace-Id"] == GIVEN
    assert "secret detail" not in response.text


def test_log_line_is_json_with_trace_id() -> None:
    token = trace_id.set(GIVEN)
    try:
        record = logging.makeLogRecord({"msg": "saved %s", "args": (7,), "fields": {"unit": 3}})
        entry = json.loads(JsonFormatter().format(record))
    finally:
        trace_id.reset(token)
    assert (entry["message"], entry["trace_id"], entry["unit"]) == ("saved 7", GIVEN, 3)
