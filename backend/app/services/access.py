"""Authorization: who may see or act on an agreement or dispute.

* Agreement: its client and contractor; jurors drawn in a dispute on one of its milestones (read-only, so they can
  review the deliverables they are judging).
* Dispute: the two parties (read + submit evidence) and every juror drawn in any round (read-only).
Everything else gets 403. Resources that are not indexed yet get 404.
"""
from __future__ import annotations
import uuid
from fastapi import HTTPException, status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Agreement, Dispute, JurorDraw, Milestone, User


def party_role(agreement: Agreement, user: User) -> str | None:
    if agreement.client_id == user.id:
        return "client"
    if agreement.contractor_id == user.id:
        return "contractor"
    return None


async def is_juror_for_agreement(db: AsyncSession, agreement_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    query = select(
        exists()
        .where(JurorDraw.juror_id == user_id)
        .where(JurorDraw.dispute_id == Dispute.id)
        .where(Dispute.milestone_id == Milestone.id)
        .where(Milestone.agreement_id == agreement_id)
    )
    return bool((await db.execute(query)).scalar())


async def is_juror_for_dispute(db: AsyncSession, dispute_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    query = select(exists().where(JurorDraw.dispute_id == dispute_id, JurorDraw.juror_id == user_id))
    return bool((await db.execute(query)).scalar())


async def agreement_role(db: AsyncSession, agreement: Agreement, user: User) -> str | None:
    return party_role(agreement, user) or (
        "juror" if await is_juror_for_agreement(db, agreement.id, user.id) else None
    )


async def require_agreement_role(db: AsyncSession, agreement: Agreement, user: User) -> str:
    role = await agreement_role(db, agreement, user)
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the agreement's parties and its jurors can view it")
    return role


async def dispute_role(db: AsyncSession, dispute: Dispute, agreement: Agreement, user: User) -> str | None:
    return party_role(agreement, user) or (
        "juror" if await is_juror_for_dispute(db, dispute.id, user.id) else None
    )


async def require_dispute_role(db: AsyncSession, dispute: Dispute, agreement: Agreement, user: User) -> str:
    role = await dispute_role(db, dispute, agreement, user)
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the dispute's parties and drawn jurors can view it")
    return role