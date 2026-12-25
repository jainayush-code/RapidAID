"""Settings come from the environment. The app refuses to start if one is wrong."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: PostgresDsn
    redis_url: RedisDsn
    jwt_secret: SecretStr = Field(min_length=32)
    data_key: SecretStr = Field(min_length=32)  # losing it makes medical notes unreadable
    health_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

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
