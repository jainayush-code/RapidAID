from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import health
from app.core.config import Settings, get_settings
from app.core.errors import add_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(config.log_level)
        app.state.settings = config
        app.state.engine = create_async_engine(str(config.database_url), pool_pre_ping=True)
        app.state.redis = Redis.from_url(str(config.redis_url))
        yield
        await app.state.redis.aclose()
        await app.state.engine.dispose()

    app = FastAPI(title="RapidAid API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    add_error_handlers(app)
    app.include_router(health.router)
    return app
