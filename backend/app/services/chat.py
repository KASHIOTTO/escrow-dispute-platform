"""Conversations: one direct thread per pair of users, plus one thread per order (shown on the order page).

Messages are 'text' (written by a person, optionally with attachments), 'offer' (a custom offer card that links
an order) or 'system' (order and escrow activity, written by the platform).
"""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.api import views
from app.db.models import Conversation, Message, Order, User

MESSAGE_NAMESPACE = uuid.UUID("3d0f7a52-94b1-4f0e-8a63-2f5f8f1c7b11")


def _ordered(first: uuid.UUID, second: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (first, second) if str(first) < str(second) else (second, first)


async def direct_conversation(session: AsyncSession, me: User, other: User,
                              service_id: uuid.UUID | None = None) -> Conversation:
    """The pair's direct thread, created on first use."""
    a, b = _ordered(me.id, other.id)
    found = (await session.execute(
        select(Conversation).where(Conversation.user_a_id == a, Conversation.user_b_id == b,
                                   Conversation.order_id.is_(None))
    )).scalar_one_or_none()
    if found is None:
        found = Conversation(id=uuid.uuid4(), user_a_id=a, user_b_id=b, service_id=service_id,
                             created_at=datetime.now(timezone.utc))
        session.add(found)
        await session.flush()
    elif service_id is not None and found.service_id != service_id:
        found.service_id = service_id  # the thread remembers the listing it was last opened from
    return found


async def order_conversation(session: AsyncSession, order: Order) -> Conversation:
    found = (await session.execute(
        select(Conversation).where(Conversation.order_id == order.id)
    )).scalar_one_or_none()
    if found is None:
        a, b = _ordered(order.client_id, order.contractor_id)
        found = Conversation(id=uuid.uuid4(), user_a_id=a, user_b_id=b, order_id=order.id,
                             service_id=order.service_id, created_at=datetime.now(timezone.utc))
        session.add(found)
        await session.flush()
    return found


def message_view(message: Message, sender: User | None) -> dict[str, Any]:
    return {
        "id": str(message.id), "conversation_id": str(message.conversation_id), "kind": message.kind,
        "body": message.body, "attachments": list(message.attachments or []), "data": message.data or {},
        "sender": views.user_card(sender) if sender is not None else None,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


async def post_message(
    session: AsyncSession, conversation: Conversation, sender: User | None, body: str, *, kind: str = "text",
    attachments: list[dict[str, Any]] | None = None, data: dict[str, Any] | None = None,
    dedupe_key: str | None = None, created_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Append a message and return the live push for both participants (None when `dedupe_key` was seen before)."""
    created_at = created_at or datetime.now(timezone.utc)
    message_id = uuid.uuid5(MESSAGE_NAMESPACE, f"{conversation.id}:{dedupe_key}") if dedupe_key else uuid.uuid4()
    inserted = (await session.execute(
        insert(Message).values(
            id=message_id, conversation_id=conversation.id, sender_id=sender.id if sender else None, kind=kind,
            body=body, attachments=attachments or [], data=data or {}, created_at=created_at,
        ).on_conflict_do_nothing(index_elements=[Message.id]).returning(Message.id)
    )).scalar_one_or_none()
    if inserted is None:
        return None
    if conversation.last_message_at is None or conversation.last_message_at < created_at:
        conversation.last_message_at = created_at
    if sender is not None:  # your own message never counts as unread for you
        if sender.id == conversation.user_a_id:
            conversation.a_last_read_at = created_at
        elif sender.id == conversation.user_b_id:
            conversation.b_last_read_at = created_at
    users = {u.id: u for u in (await session.execute(
        select(User).where(User.id.in_([conversation.user_a_id, conversation.user_b_id])))).scalars()}
    view = {
        "id": str(message_id), "conversation_id": str(conversation.id), "kind": kind, "body": body,
        "attachments": attachments or [], "data": data or {},
        "sender": views.user_card(sender) if sender is not None else None, "created_at": created_at.isoformat(),
    }
    return {"type": "message", "participants": [u.wallet_address for u in users.values()],
            "conversation_id": str(conversation.id),
            "order_id": str(conversation.order_id) if conversation.order_id else None, "message": view}


def last_read(conversation: Conversation, user: User) -> datetime | None:
    return conversation.a_last_read_at if user.id == conversation.user_a_id else conversation.b_last_read_at


async def unread_counts(session: AsyncSession, user: User, conversation_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Messages written by the other person since the caller last opened each thread."""
    if not conversation_ids:
        return {}
    mine_a = Conversation.user_a_id == user.id
    marker = case((mine_a, Conversation.a_last_read_at), else_=Conversation.b_last_read_at)
    rows = await session.execute(
        select(Message.conversation_id, func.count())
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Message.conversation_id.in_(conversation_ids), Message.kind != "system",
               Message.sender_id.is_not(None), Message.sender_id != user.id,
               (marker.is_(None)) | (Message.created_at > marker))
        .group_by(Message.conversation_id)
    )
    return {conversation_id: count for conversation_id, count in rows.all()}


async def total_unread(session: AsyncSession, user: User) -> int:
    ids = list((await session.execute(
        select(Conversation.id).where((Conversation.user_a_id == user.id) | (Conversation.user_b_id == user.id))
    )).scalars())
    return sum((await unread_counts(session, user, ids)).values())
