"""The live connections: drivers send positions, screens receive the city.

A separate program, because it holds a connection per person. Restarting or losing it must
never affect a booking, and bookings must never wait for it.
"""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.models  # noqa: F401 - see that file
from app.core import health
from app.core.config import Settings, get_settings
from app.core.db import connect, is_outage
from app.core.live import CHANNEL
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.dispatch.travel import TravelTimes
from app.fleet.models import Ambulance
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import InvalidToken, user_from_token
from app.tracking.etas import Etas
from app.tracking.picture import City, take
from app.tracking.positions import Positions

log = logging.getLogger("app.tracking")
PICTURE_SECONDS = 1.0
SHARE_SECONDS = 0.5
SAVE_SECONDS = 5.0
SIGN_IN_SECONDS = 5.0
SEND_SECONDS = 5.0  # a screen that cannot keep up is dropped; it will reconnect
SHORTEST_GAP_SECONDS = 0.5
SIGN_IN_AGAIN = 4401
BAD_MESSAGE = 4400
TRY_AGAIN_LATER = 1013


class SignIn(BaseModel):
    token: str = Field(max_length=2000)


class Report(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class Gateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = connect(settings, connections=10)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.redis = Redis.from_url(
            str(settings.redis_url), socket_timeout=2, socket_connect_timeout=2
        )
        self.positions = Positions(self.redis, self.sessions)
        self.travel = TravelTimes(str(settings.osrm_url) if settings.osrm_url else None)
        self.etas = Etas(self.travel)
        self.city: City | None = None
        self.watchers: dict[WebSocket, User] = {}
        self.drivers: dict[int, set[WebSocket]] = {}

    async def sign_in(
        self, socket: WebSocket, *roles: Role
    ) -> tuple[User, float, int | None] | None:
        """The user, how long the token lasts, and a driver's unit. The token is the first
        message, so it never appears in an address or a log."""
        await socket.accept()
        try:
            message = await asyncio.wait_for(socket.receive_text(), SIGN_IN_SECONDS)
            token = SignIn.model_validate_json(message).token
            async with self.sessions() as session:
                user, ends = await user_from_token(session, token, self.settings)
                unit_id = await session.scalar(
                    select(Ambulance.id).where(Ambulance.driver_id == user.id)
                )
        except (TimeoutError, ValidationError, InvalidToken):
            await socket.close(SIGN_IN_AGAIN)
            return None
        except Exception as error:
            if not is_outage(error):
                raise
            await socket.close(TRY_AGAIN_LATER)  # every screen reconnects by itself
            return None
        if user.role not in roles:
            await socket.close(SIGN_IN_AGAIN)
            return None
        return user, (ends - datetime.now(UTC)).total_seconds(), unit_id

    async def driver(self, socket: WebSocket) -> None:
        signed_in = await self.sign_in(socket, Role.DRIVER)
        if signed_in is None:
            return
        user, seconds_left, unit_id = signed_in
        if unit_id is None:
            await socket.close(SIGN_IN_AGAIN)
            return
        self.drivers.setdefault(user.id, set()).add(socket)
        last = 0.0
        try:
            async with asyncio.timeout(seconds_left):
                while True:
                    report = Report.model_validate_json(await socket.receive_text())
                    if time.monotonic() - last >= SHORTEST_GAP_SECONDS:
                        last = time.monotonic()
                        self.positions.report(unit_id, report.latitude, report.longitude)
                    # An answer to every report lets the phone notice a dead connection.
                    await socket.send_text('{"received":true}')
        except TimeoutError:
            await socket.close(SIGN_IN_AGAIN)
        except ValidationError:
            await socket.close(BAD_MESSAGE)
        finally:
            sockets = self.drivers.get(user.id, set())
            sockets.discard(socket)
            if not sockets:
                self.drivers.pop(user.id, None)

    async def watch(self, socket: WebSocket) -> None:
        signed_in = await self.sign_in(socket, Role.CALLER, Role.DISPATCHER)
        if signed_in is None:
            return
        user, seconds_left, _ = signed_in
        self.watchers[socket] = user
        try:
            async with asyncio.timeout(seconds_left):
                while True:  # nothing is expected; this notices when the screen goes away
                    await socket.receive_text()
        except TimeoutError:
            await socket.close(SIGN_IN_AGAIN)
        finally:
            self.watchers.pop(socket, None)

    async def send_picture(self) -> None:
        if not self.watchers:
            return
        fixes = await self.positions.latest()
        async with self.sessions() as session:
            self.city = city = await take(session, fixes, self.etas.current())
        for_staff = city.picture.model_dump_json()

        async def send(socket: WebSocket, user: User) -> None:
            own = user.role == Role.CALLER
            message = city.for_caller(user.id).model_dump_json() if own else for_staff
            try:
                await asyncio.wait_for(socket.send_text(message), SEND_SECONDS)
            except Exception:  # gone or too slow: its own loop will finish
                self.watchers.pop(socket, None)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(socket.close(), 1)

        await asyncio.gather(*(send(s, u) for s, u in list(self.watchers.items())))

    async def refresh_etas(self) -> None:
        if self.city and self.watchers:
            await self.etas.refresh(self.city.picture)

    async def pass_on_trip_changes(self) -> None:
        async with self.redis.pubsub() as channel:
            await channel.subscribe(CHANNEL)
            while True:
                message = await channel.get_message(ignore_subscribe_messages=True, timeout=1)
                if message is None:
                    continue
                driver_id = json.loads(message["data"])["driver_id"]
                for socket in list(self.drivers.get(driver_id, ())):
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(socket.send_text('{"trip":"changed"}'), 1)

    async def forever(self, work: Callable[[], Awaitable[None]], every: float) -> None:
        """Repeat, whatever goes wrong. A steady beat: slow work shortens the next wait."""
        while True:
            started = time.monotonic()
            try:
                await work()
            except Exception:
                log.exception("%s failed", getattr(work, "__name__", "task"))
            await asyncio.sleep(max(0.05, every - (time.monotonic() - started)))

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        tasks = [
            asyncio.create_task(self.forever(work, every))
            for work, every in (
                (self.send_picture, PICTURE_SECONDS),
                (self.refresh_etas, PICTURE_SECONDS),
                (self.positions.share, SHARE_SECONDS),
                (self.positions.save, SAVE_SECONDS),
                (self.pass_on_trip_changes, 1.0),
            )
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(Exception):
                await self.positions.save()  # nothing heard before a restart is lost
            await self.positions.share()
            await self.travel.close()
            await self.redis.aclose()
            await self.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or get_settings()
    configure_telemetry("tracking", config)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(config.log_level)
        app.state.gateway = gateway = Gateway(config)
        # For the health routes, which are the same as in the main API.
        app.state.settings, app.state.engine, app.state.redis = (
            config,
            gateway.engine,
            gateway.redis,
        )
        async with gateway.running():
            yield

    app = FastAPI(title="RapidAid live tracking", lifespan=lifespan, openapi_url=None)
    app.include_router(health.router)

    @app.websocket("/ws/driver")
    async def driver(socket: WebSocket) -> None:
        with contextlib.suppress(WebSocketDisconnect):
            await app.state.gateway.driver(socket)

    @app.websocket("/ws/live")
    async def live(socket: WebSocket) -> None:
        with contextlib.suppress(WebSocketDisconnect):
            await app.state.gateway.watch(socket)

    return app
