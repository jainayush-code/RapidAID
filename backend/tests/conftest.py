import os
import secrets
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

# Set before the app is imported, because settings are read once.
os.environ |= {
    "ENVIRONMENT": "test",
    "DATABASE_URL": "postgresql+asyncpg://u:p@127.0.0.1:1/db",
    "REDIS_URL": "redis://127.0.0.1:1",
    "JWT_SECRET": secrets.token_hex(32),
    "DATA_KEY": secrets.token_hex(32),
}

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.waiting_utils import wait_for_logs

from app.core.config import Settings, get_settings
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import create_access_token, hasher
from app.main import create_app

if TYPE_CHECKING:
    from tests.city import City

PASSWORD = "correct horse battery"  # noqa: S105 - test value
PASSWORD_HASH = hasher.hash(PASSWORD)
Sql = Callable[..., list[Any]]
Headers = dict[str, str]
SignedIn = Callable[..., Headers]


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with PostgresContainer("postgis/postgis:17-3.5", driver="asyncpg") as container:
        url = container.get_connection_url()
        config = Config(str(Path(__file__).parent.parent / "alembic.ini"))
        config.attributes["database_url"] = url
        command.upgrade(config, "head")
        yield url


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:8-alpine") as container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}"


@pytest.fixture(scope="session")
def kafka() -> Iterator[str]:
    with socket.socket() as probe:  # Kafka must know its outside address before it starts
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    container = DockerContainer("apache/kafka-native:4.1.0").with_bind_ports(9092, port)
    for name, value in {
        "NODE_ID": "1",
        "PROCESS_ROLES": "broker,controller",
        "LISTENERS": "PLAINTEXT://:9092,CONTROLLER://:9093",
        "ADVERTISED_LISTENERS": f"PLAINTEXT://127.0.0.1:{port}",
        "LISTENER_SECURITY_PROTOCOL_MAP": "PLAINTEXT:PLAINTEXT,CONTROLLER:PLAINTEXT",
        "CONTROLLER_LISTENER_NAMES": "CONTROLLER",
        "CONTROLLER_QUORUM_VOTERS": "1@localhost:9093",
        "OFFSETS_TOPIC_REPLICATION_FACTOR": "1",
        "GROUP_INITIAL_REBALANCE_DELAY_MS": "0",
        "AUTO_CREATE_TOPICS_ENABLE": "false",
    }.items():
        container.with_env(f"KAFKA_{name}", value)
    with container:
        wait_for_logs(container, "Kafka Server started", timeout=60)
        yield f"127.0.0.1:{port}"


@pytest.fixture
def settings(database_url: str, redis_url: str) -> Settings:
    changes = {"database_url": database_url, "redis_url": redis_url}
    return Settings.model_validate(get_settings().model_dump() | changes)


async def clean(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        # Switches triggers off for this transaction only, so append-only tables empty too.
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(
            text(
                "TRUNCATE users, hospitals, ambulances, incidents, audit_log, outbox_events,"
                " trip_events, analytics_offsets CASCADE"
            )
        )
        await connection.execute(text("UPDATE city_mode SET surge = false"))


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app) as test_client:
        assert test_client.portal
        test_client.portal.call(clean, app.state.engine)
        test_client.portal.call(app.state.redis.flushdb)
        yield test_client


@pytest.fixture
def sql(client: TestClient) -> Sql:
    """Run one statement directly, to set up or inspect what the API does not show."""

    def run(statement: Any, **values: Any) -> list[Any]:
        async def go() -> list[Any]:
            async with client.app.state.engine.begin() as connection:  # type: ignore[attr-defined]
                query = text(statement) if isinstance(statement, str) else statement
                result = await connection.execute(query, values)
                return list(result.all()) if result.returns_rows else []

        assert client.portal
        return client.portal.call(go)

    return run


@pytest.fixture
def signed_in(client: TestClient, sql: Sql, settings: Settings) -> SignedIn:
    """Create a user and return headers that sign them in."""

    def make(role: Role, hospital_id: int | None = None) -> Headers:
        [(user_id,)] = sql(
            insert(User)
            .values(
                email=f"{secrets.token_hex(6)}@example.com",
                password_hash=PASSWORD_HASH,
                role=role,
                hospital_id=hospital_id,
            )
            .returning(User.id)
        )
        return {"Authorization": f"Bearer {create_access_token(user_id, settings)}"}

    return make


@pytest.fixture
def city(client: TestClient, signed_in: SignedIn, sql: Sql) -> "City":
    from tests.city import City  # it imports this file

    return City(client, signed_in, sql)
