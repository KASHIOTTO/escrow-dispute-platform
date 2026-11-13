"""Inbox: direct threads between two users and the thread attached to each order."""
from __future__ import annotations
import re
from datetime import datetime, timezone
from typing import Annotated, Any
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from app.api import views
from app.api.deps import CurrentUser, DbSession
from app.api.users import find_user
from app.db.models import Conversation, Message, Service, User
from app.services import chat, notify

router = APIRouter(prefix="/api/v1/conversations", tags=["messages"])
_CID = re.compile(r"^[A-Za-z0-9]{10,100}$")


class Attachment(BaseModel):
    cid: str
    filename: str = Field(default="file", max_length=255)
    content_type: str | None = Field(default=None, max_length=127)
    size_bytes: int | None = Field(default=None, ge=0)

    @field_validator("cid")
    @classmethod
    def _cid(cls, value: str) -> str:
        if not _CID.match(value):
            raise ValueError("must be an IPFS CID (upload the file with POST /api/v1/ipfs/upload)")
        return value


class MessageInput(BaseModel):
    body: str = Field(default="", max_length=5000)
    attachments: list[Attachment] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _not_empty(self) -> "MessageInput":
        self.body = self.body.strip()
        if not self.body and not self.attachments:
            raise ValueError("write a message or attach a file")
        return self


class StartConversation(BaseModel):
    recipient: str = Field(description="Username or wallet address")
    service_id: UUID | None = Field(default=None, description="The listing the conversation is about")
    message: MessageInput | None = None


async def _mine(db, conversation_id: UUID, user: User) -> Conversation:
    conversation = (await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
        .options(selectinload(Conversation.user_a), selectinload(Conversation.user_b),
                 selectinload(Conversation.order))
    )).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    if user.id not in (conversation.user_a_id, conversation.user_b_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This is not your conversation")
    return conversation


def _view(conversation: Conversation, user: User, last: Message | None, unread: int,
          service: Service | None = None) -> dict[str, Any]:
    other = conversation.user_b if conversation.user_a_id == user.id else conversation.user_a
    order = conversation.order
    images = list(service.images or []) if service is not None else []
    return {
        "id": str(conversation.id), "kind": "order" if conversation.order_id else "direct",
        "other": views.user_card(other),
        "order": {"id": str(order.id), "order_number": order.order_number, "title": order.title,
                  "status": order.status} if order is not None else None,
        "service": {"id": str(service.id), "title": service.title, "cover_cid": images[0] if images else None,
                    "seller_id": str(service.seller_id)} if service is not None else None,
        "last_message": {
            "kind": last.kind, "body": last.body or ("Attachment" if last.attachments else ""),
            "mine": last.sender_id == user.id, "created_at": last.created_at.isoformat() if last.created_at else None,
        } if last is not None else None,
        "last_message_at": conversation.last_message_at.isoformat() if conversation.last_message_at else None,
        "unread": unread,
    }


@router.get("", summary="The caller's conversations, most recent first")
async def list_conversations(user: CurrentUser, db: DbSession) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(Conversation).where(or_(Conversation.user_a_id == user.id, Conversation.user_b_id == user.id),
                                   Conversation.last_message_at.is_not(None))
        .options(selectinload(Conversation.user_a), selectinload(Conversation.user_b),
                 selectinload(Conversation.order))
        .order_by(Conversation.last_message_at.desc())
    )).scalars().all()
    ids = [c.id for c in rows]
    unread = await chat.unread_counts(db, user, ids)
    latest: dict[UUID, Message] = {}
    if ids:
        newest = (select(Message.conversation_id, func.max(Message.created_at).label("at"))
                  .where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id).subquery())
        for message in (await db.execute(
            select(Message).join(newest, (Message.conversation_id == newest.c.conversation_id)
                                 & (Message.created_at == newest.c.at))
        )).scalars():
            latest[message.conversation_id] = message
    service_ids = {c.service_id for c in rows if c.service_id}
    services = {s.id: s for s in (await db.execute(select(Service).where(Service.id.in_(service_ids)))).scalars()} \
        if service_ids else {}
    return [_view(c, user, latest.get(c.id), unread.get(c.id, 0), services.get(c.service_id)) for c in rows]


@router.post("", summary="Open (or reuse) the direct conversation with another user")
async def start_conversation(body: StartConversation, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    other = await find_user(db, body.recipient)
    if other is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    if other.id == user.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot message yourself")
    service = None
    if body.service_id is not None:
        service = await db.get(Service, body.service_id)
    conversation = await chat.direct_conversation(db, user, other, service.id if service else None)
    live: list[dict[str, Any] | None] = []
    if body.message is not None:
        live += await _send(db, conversation, user, other, body.message)
    await db.commit()
    await notify.publish(live)
    conversation = await _mine(db, conversation.id, user)
    return _view(conversation, user, None, 0, service)


async def _send(db, conversation: Conversation, user: User, other: User, body: MessageInput) -> list[Any]:
    live = [await chat.post_message(db, conversation, user, body.body,
                                    attachments=[a.model_dump() for a in body.attachments])]
    link = f"/orders/{conversation.order_id}" if conversation.order_id else f"/inbox/{conversation.id}"
    preview = body.body[:140] or "Sent an attachment"
    # One unread notification per thread: later messages refresh it instead of stacking up.
    from app.db.models import Notification

    existing = (await db.execute(
        select(Notification).where(Notification.user_id == other.id, Notification.type == "message",
                                   Notification.read_at.is_(None),
                                   Notification.data["conversation_id"].astext == str(conversation.id))
    )).scalars().first()
    if existing is not None:
        existing.body, existing.created_at = preview, datetime.now(timezone.utc)
        live.append({"type": "notification", "participants": [other.wallet_address],
                     "notification": notify.notification_view(existing)})
    else:
        live.append(await notify.notify(db, other, type="message", title=f"New message from {views.display_name(user)}",
                                        body=preview, link=link, data={"conversation_id": str(conversation.id)}))
    return live


@router.get("/{conversation_id}", summary="One conversation's header")
async def get_conversation(conversation_id: UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    conversation = await _mine(db, conversation_id, user)
    unread = (await chat.unread_counts(db, user, [conversation.id])).get(conversation.id, 0)
    service = await db.get(Service, conversation.service_id) if conversation.service_id else None
    return _view(conversation, user, None, unread, service)


@router.get("/{conversation_id}/messages", summary="Messages, oldest first (page backwards with `before`)")
async def list_messages(
    conversation_id: UUID, user: CurrentUser, db: DbSession,
    before: Annotated[datetime | None, Query(description="Only messages older than this timestamp")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:
    conversation = await _mine(db, conversation_id, user)
    query = select(Message).where(Message.conversation_id == conversation.id).options(selectinload(Message.sender))
    if before is not None:
        query = query.where(Message.created_at < before)
    rows = list((await db.execute(query.order_by(Message.created_at.desc(), Message.id).limit(limit + 1))).scalars())
    has_more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    return {"items": [chat.message_view(m, m.sender) for m in rows], "has_more": has_more}


@router.post("/{conversation_id}/messages", status_code=status.HTTP_201_CREATED, summary="Send a message")
async def send_message(conversation_id: UUID, body: MessageInput, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    conversation = await _mine(db, conversation_id, user)
    other = conversation.user_b if conversation.user_a_id == user.id else conversation.user_a
    live = await _send(db, conversation, user, other, body)
    await db.commit()
    await notify.publish(live)
    return live[0]["message"]


@router.post("/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT, summary="Mark a conversation read")
async def mark_read(conversation_id: UUID, user: CurrentUser, db: DbSession) -> Response:
    conversation = await _mine(db, conversation_id, user)
    now = datetime.now(timezone.utc)
    if conversation.user_a_id == user.id:
        conversation.a_last_read_at = now
    else:
        conversation.b_last_read_at = now
    from app.db.models import Notification

    for row in (await db.execute(
        select(Notification).where(Notification.user_id == user.id, Notification.type == "message",
                                   Notification.read_at.is_(None),
                                   Notification.data["conversation_id"].astext == str(conversation.id))
    )).scalars():
        row.read_at = now
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
