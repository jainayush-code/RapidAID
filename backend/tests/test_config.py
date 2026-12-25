import pytest
from pydantic import ValidationError

from app.core.config import Settings

DATABASE = "postgresql+asyncpg://u:p@localhost/db"
REDIS = "redis://localhost"


def load(monkeypatch: pytest.MonkeyPatch, **values: str) -> Settings:
    for name in ("DATABASE_URL", "REDIS_URL", "LOG_LEVEL", "ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return Settings()


def test_valid_settings_load(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load(monkeypatch, DATABASE_URL=DATABASE, REDIS_URL=REDIS).log_level == "INFO"


@pytest.mark.parametrize(
    "values",
    [
        {"REDIS_URL": REDIS},
        {"DATABASE_URL": "postgresql://u:p@localhost/db", "REDIS_URL": REDIS},
        {"DATABASE_URL": DATABASE, "REDIS_URL": "http://localhost"},
        {"DATABASE_URL": DATABASE, "REDIS_URL": REDIS, "LOG_LEVEL": "LOUD"},
    ],
    ids=["missing database", "blocking driver", "not redis", "unknown log level"],
)
def test_bad_settings_stop_the_app(monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        load(monkeypatch, **values)
