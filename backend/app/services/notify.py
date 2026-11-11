"""Notifications: a persistent row per recipient plus a live push over the WebSocket hub.

`notify()` adds the row to the caller's session and returns the live message; the caller commits and then calls
`publish()` with every message it collected, so nothing is pushed for a transaction that rolled back.
"""
from __future__ import annotations
import json
import logging
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Iterable
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import env_str
from app.db.models import Notification, User

logger = logging.getLogger("escrow.notify")
CHANNEL = "escrow:notifications"


def notification_view(row: Notification) -> dict[str, Any]:
    return {
        "id": str(row.id), "type": row.type, "title": row.title, "body": row.body, "link": row.link,
        "data": row.data or {}, "read": row.read_at is not None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def notify(session: AsyncSession, user: User, *, type: str, title: str, body: str = "",
                 link: str | None = None, data: dict[str, Any] | None = None,
                 dedupe_key: str | None = None) -> dict[str, Any] | None:
    """Create a notification for `user`. Returns the live message, or None when `dedupe_key` already exists."""
    values = dict(id=uuid.uuid4(), user_id=user.id, type=type, title=title[:200], body=body, link=link,
                  data=data or {}, dedupe_key=dedupe_key, created_at=datetime.now(timezone.utc))
    stmt = insert(Notification).values(**values)
    if dedupe_key is not None:
        stmt = stmt.on_conflict_do_nothing(constraint="unique_notification_dedupe")
    result = await session.execute(stmt.returning(Notification.id))
    if result.scalar_one_or_none() is None:
        return None
    return {
        "type": "notification", "participants": [user.wallet_address],
        "notification": {"id": str(values["id"]), "type": type, "title": values["title"], "body": body, "link": link,
                         "data": data or {}, "read": False, "created_at": values["created_at"].isoformat()},
    }


async def notify_many(session: AsyncSession, users: Iterable[User], **kwargs: Any) -> list[dict[str, Any]]:
    messages = []
    seen: set[uuid.UUID] = set()
    for user in users:
        if user is None or user.id in seen:
            continue
        seen.add(user.id)
        message = await notify(session, user, **kwargs)
        if message is not None:
            messages.append(message)
    return messages


async def users_by_id(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, User]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = (await session.execute(select(User).where(User.id.in_(wanted)))).scalars()
    return {row.id: row for row in rows}


@lru_cache(maxsize=None)
def _redis(redis_url: str):
    from redis.asyncio import Redis

    return Redis.from_url(redis_url, decode_responses=True)


async def publish(messages: Iterable[dict[str, Any] | None]) -> None:
    """Push live messages to their participants. Best effort: the database rows are the source of truth."""
    pending = [m for m in messages if m]
    if not pending:
        return
    redis_url = env_str("REDIS_URL")
    if redis_url:
        try:
            client = _redis(redis_url)
            for message in pending:
                await client.publish(CHANNEL, json.dumps(message, default=str))
            return
        except Exception:
            logger.exception("Could not publish %d live message(s) to Redis; delivering in-process", len(pending))
    from app.api.realtime import hub

    for message in pending:
        hub.dispatch(message)
