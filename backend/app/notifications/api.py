from datetime import UTC, datetime

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from app.core.db import Db
from app.identity.security import CurrentUser
from app.notifications.models import Notification

router = APIRouter(prefix="/notifications", tags=["notifications"])
LATEST = 20


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    incident_id: int
    message: str
    created_at: datetime
    read_at: datetime | None


class Inbox(BaseModel):
    unread: int
    items: list[NotificationOut]


class ReadUpTo(BaseModel):
    id: int  # the newest one the person has seen, so later arrivals stay unread


@router.get("")
async def inbox(user: CurrentUser, session: Db) -> Inbox:
    own = Notification.user_id == user.id
    items = await session.scalars(
        select(Notification).where(own).order_by(Notification.id.desc()).limit(LATEST)
    )
    unread = await session.scalar(
        select(func.count()).select_from(Notification).where(own, Notification.read_at.is_(None))
    )
    return Inbox(unread=unread or 0, items=[NotificationOut.model_validate(item) for item in items])


@router.post("/read", status_code=204)
async def mark_read(body: ReadUpTo, user: CurrentUser, session: Db) -> None:
    await session.execute(
        update(Notification)
        .where(
            Notification.user_id == user.id,
            Notification.id <= body.id,
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    await session.commit()
