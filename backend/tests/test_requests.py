import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.logging import JsonFormatter
from app.core.middleware import route_of
from app.core.telemetry import continue_trace, tracer
from app.main import create_app

GIVEN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(get_settings())  # its addresses lead nowhere, so both look down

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
    parent = continue_trace(f"00-{GIVEN}-0123456789abcdef-01")
    with tracer.start_as_current_span("work", parent):
        record = logging.makeLogRecord({"msg": "saved %s", "args": (7,), "fields": {"unit": 3}})
        entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["trace_id"], entry["unit"]) == ("saved 7", GIVEN, 3)


def test_a_trace_started_in_the_browser_continues(client: TestClient) -> None:
    sent = {"traceparent": f"00-{GIVEN}-0123456789abcdef-01"}
    assert client.get("/nothing-here", headers=sent).headers["X-Trace-Id"] == GIVEN


def test_metrics_use_the_route_and_not_each_address() -> None:
    scope = {"path": "/api/v1/incidents/42/note", "route": 1, "path_params": {"incident_id": 42}}
    assert route_of(scope) == "/api/v1/incidents/{incident_id}/note"
    assert route_of({"path": "/invented/by/a/stranger"}) == "unknown"


def test_a_database_outage_is_reported_as_one(client: TestClient) -> None:
    person = {"email": "a@example.com", "password": "anything"}
    response = client.post("/api/v1/auth/login", json=person)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unavailable"
