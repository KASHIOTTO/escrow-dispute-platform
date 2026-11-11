"""Notification centre: the persistent list behind the bell (live pushes arrive over WS /api/v1/ws)."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Annotated, Any
from uuid import UUID
from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from app.api.deps import CurrentUser, DbSession
from app.db.models import Notification
from app.services.notify import notification_view

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


class MarkRead(BaseModel):
    ids: list[UUID] | None = None  # omitted = everything


@router.get("", summary="The caller's notifications, newest first")
async def list_notifications(
    user: CurrentUser, db: DbSession,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    condition = [Notification.user_id == user.id]
    if unread_only:
        condition.append(Notification.read_at.is_(None))
    rows = (await db.execute(
        select(Notification).where(*condition).order_by(Notification.created_at.desc(), Notification.id)
        .limit(limit).offset(offset)
    )).scalars().all()
    total = (await db.execute(select(func.count()).select_from(Notification).where(*condition))).scalar_one()
    unread = (await db.execute(
        select(func.count()).select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
    )).scalar_one()
    return {"items": [notification_view(r) for r in rows], "total": total, "unread": unread,
            "limit": limit, "offset": offset}


@router.post("/read", status_code=status.HTTP_204_NO_CONTENT, summary="Mark notifications read (all, or the given ids)")
async def mark_read(body: MarkRead, user: CurrentUser, db: DbSession) -> Response:
    statement = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if body.ids is not None:
        statement = statement.where(Notification.id.in_(body.ids))
    await db.execute(statement.values(read_at=datetime.now(timezone.utc)))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
