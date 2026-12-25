"""Settings come from the environment. The app refuses to start if one is wrong."""

from functools import lru_cache
from typing import Any, Literal, Self

from pydantic import (
    Field,
    HttpUrl,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: PostgresDsn
    redis_url: RedisDsn
    jwt_secret: SecretStr = Field(min_length=32)
    data_key: SecretStr = Field(min_length=32)  # losing it makes medical notes unreadable
    # Set only for a public demo. It is shown to every visitor, and medical notes are not kept.
    demo_password: SecretStr | None = None
    # A language model for second opinions on severity, at any service with the common chat
    # interface. Without it the word list is used alone.
    llm_url: HttpUrl | None = None
    llm_key: SecretStr | None = None
    llm_model: str | None = None
    llm_options: dict[str, Any] = {"max_tokens": 1000}
    llm_timeout_seconds: float = Field(default=8.0, gt=0, le=60)
    osrm_url: HttpUrl | None = None  # without it, travel times are estimated
    kafka_servers: str = "localhost:9092"
    otel_url: HttpUrl | None = None  # an OpenTelemetry collector, if there is one
    diversion: bool = True  # may a unit be called back from a minor case for a P1?
    offer_seconds: int = Field(default=30, ge=1, le=300)
    position_max_age_seconds: int = Field(default=30, ge=5, le=600)
    alert_p1_seconds: int = Field(default=60, ge=1)
    alert_no_unit_seconds: int = Field(default=120, ge=1)
    alert_signal_seconds: int = Field(default=60, ge=1)
    dispatch_interval_seconds: float = Field(default=0.5, gt=0, le=10)
    health_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    @field_validator(
        "osrm_url", "otel_url", "demo_password", "llm_url", "llm_key", "llm_model", mode="before"
    )
    @classmethod
    def blank_means_unset(cls, value: object) -> object:
        return value or None

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, value: PostgresDsn) -> PostgresDsn:
        if value.scheme != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must start with postgresql+asyncpg://")
        return value

    @model_validator(mode="after")
    def refuse_local_secrets_in_production(self) -> Self:
        secrets = (self.jwt_secret.get_secret_value(), self.data_key.get_secret_value())
        if self.environment == "production" and any(s.startswith("local-only") for s in secrets):
            raise ValueError("JWT_SECRET and DATA_KEY still have their local development values")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
