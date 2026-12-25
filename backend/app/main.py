from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import admin
from app.analytics import api as analytics
from app.core import health
from app.core.config import Settings, get_settings
from app.core.errors import add_error_handlers
from app.core.limits import RateLimiter
from app.core.live import Live
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.telemetry import configure_telemetry
from app.dispatch import api as dispatch
from app.fleet import api as fleet
from app.hospitals import api as hospitals
from app.identity import api as identity
from app.incidents import api as incidents
from app.notifications import api as notifications
from app.simulation import api as simulation
from app.tracking.picture import LivePicture


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or get_settings()
    configure_telemetry("api", config)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(config.log_level)
        app.state.settings = config
        app.state.engine = create_async_engine(
            str(config.database_url), pool_pre_ping=True, pool_size=20
        )
        app.state.sessions = async_sessionmaker(app.state.engine, expire_on_commit=False)
        app.state.redis = Redis.from_url(str(config.redis_url))
        app.state.live = Live(app.state.redis)
        app.state.limiter = RateLimiter(app.state.redis)
        yield
        await app.state.redis.aclose()
        await app.state.engine.dispose()

    app = FastAPI(title="RapidAid API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    add_error_handlers(app)
    app.include_router(health.router)
    v1 = APIRouter(prefix="/api/v1")
    for module in (
        identity,
        incidents,
        dispatch,
        fleet,
        hospitals,
        notifications,
        analytics,
        simulation,
        admin,
    ):
        v1.include_router(module.router)
    app.include_router(v1)

    @app.webhooks.post("live-picture")
    def live_picture(body: LivePicture) -> None:
        """Not a route: describes the messages on /ws/live, so the web app gets their types."""

    return app
