"""Readiness against real PostgreSQL and Redis, started by Testcontainers."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app

pytestmark = pytest.mark.integration


def readiness(database_url: str, redis_url: str) -> tuple[int, dict[str, str]]:
    settings = Settings.model_validate(
        get_settings().model_dump() | {"database_url": database_url, "redis_url": redis_url}
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")
        return response.status_code, response.json()


def test_ready_when_both_are_up(database_url: str, redis_url: str) -> None:
    assert readiness(database_url, redis_url) == (
        200,
        {"status": "ready", "database": "up", "redis": "up"},
    )


def test_still_ready_when_redis_is_down(database_url: str) -> None:
    assert readiness(database_url, "redis://127.0.0.1:1") == (
        200,
        {"status": "degraded", "database": "up", "redis": "down"},
    )
