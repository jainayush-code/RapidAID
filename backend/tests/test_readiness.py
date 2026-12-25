"""Readiness against real PostgreSQL and Redis, started by Testcontainers."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("postgis/postgis:17-3.5", driver="asyncpg") as container:
        yield container.get_connection_url()


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:8-alpine") as container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}"


def readiness(database_url: str, redis_url: str) -> tuple[int, dict[str, str]]:
    settings = Settings.model_validate(
        {"environment": "test", "database_url": database_url, "redis_url": redis_url}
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
