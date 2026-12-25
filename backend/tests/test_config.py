import pytest
from pydantic import ValidationError

from app.core.config import Settings

DATABASE = "postgresql+asyncpg://u:p@localhost/db"
REDIS = "redis://localhost"
SECRETS = {"JWT_SECRET": "j" * 32, "DATA_KEY": "d" * 32}
GOOD = {"DATABASE_URL": DATABASE, "REDIS_URL": REDIS, **SECRETS}


def load(monkeypatch: pytest.MonkeyPatch, **values: str) -> Settings:
    for name in ("DATABASE_URL", "REDIS_URL", "LOG_LEVEL", "ENVIRONMENT", "JWT_SECRET", "DATA_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return Settings()


def test_valid_settings_load(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load(monkeypatch, **GOOD).log_level == "INFO"


@pytest.mark.parametrize(
    "values",
    [
        {"DATABASE_URL": ""},
        {"DATABASE_URL": "postgresql://u:p@localhost/db"},
        {"REDIS_URL": "http://localhost"},
        {"LOG_LEVEL": "LOUD"},
        {"JWT_SECRET": "short"},
        {"ENVIRONMENT": "production", "DATA_KEY": "local-only-" + "x" * 32},
    ],
    ids=["no database", "blocking driver", "not redis", "log level", "weak secret", "local secret"],
)
def test_bad_settings_stop_the_app(monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        load(monkeypatch, **(GOOD | values))
