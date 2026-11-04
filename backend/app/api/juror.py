"""Spec endpoint 3: juror dashboard (GET /api/v1/juror/{wallet_address}/disputes)."""
from __future__ import annotations
from datetime import datetime
from uuid import UUID
from fastapi import APIRouter, HTTPException, Path, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from web3 import Web3
from app.api import views
from app.api.deps import CurrentUser, DbSession
from app.api.users import ADDRESS_PATTERN
from app.db.models import Dispute, JurorDraw, Milestone, VotingRound

router = APIRouter(prefix="/api/v1/juror", tags=["juror"])


class DrawnDispute(BaseModel):
    # Spec fields
    dispute_id: int = Field(description="The court's on-chain dispute id")
    court_name: str
    current_phase: str = Field(description="WAITING | COMMIT | REVEAL | APPEAL | RESOLVED")
    commit_deadline: datetime
    reveal_deadline: datetime
    drawn_votes_count: int
    # Additions for the juror page
    dispute_uuid: UUID
    arbitrator_address: str
    round_index: int
    phase_deadline: datetime | None
    has_committed: bool
    has_revealed: bool
    agreement_id: UUID
    milestone_index: int
    amount_wei: str


class JurorDashboard(BaseModel):
    wallet_address: str
    active_drawn_disputes: list[DrawnDispute]
    past_disputes: list[DrawnDispute] = Field(
        description="Draws in resolved disputes or in earlier rounds of ongoing ones (history)")


@router.get("/{wallet_address}/disputes", response_model=JurorDashboard,
            summary="Disputes the juror has been drawn in (only for the signed-in juror)")
async def juror_dashboard(
    user: CurrentUser,
    db: DbSession,
    wallet_address: str = Path(pattern=ADDRESS_PATTERN),
) -> JurorDashboard:
    address = Web3.to_checksum_address(wallet_address)
    if address != user.wallet_address:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only open your own juror dashboard")

    draws = (await db.execute(
        select(JurorDraw).where(JurorDraw.juror_id == user.id)
        .options(selectinload(JurorDraw.dispute).selectinload(Dispute.milestone).selectinload(Milestone.agreement),
                 selectinload(JurorDraw.dispute).selectinload(Dispute.voting_rounds))
    )).scalars().all()

    active: list[DrawnDispute] = []
    past: list[DrawnDispute] = []
    for draw in draws:
        dispute = draw.dispute
        rnd: VotingRound | None = next((r for r in dispute.voting_rounds if r.round_index == draw.round_index), None)
        if rnd is None:
            continue  # round not indexed yet
        item = DrawnDispute(
            dispute_id=int(dispute.arbitrator_dispute_id),
            court_name=views.court_name(dispute.subcourt_id),
            current_phase=dispute.state,
            commit_deadline=rnd.commit_deadline,
            reveal_deadline=rnd.reveal_deadline,
            drawn_votes_count=draw.drawn_votes,
            dispute_uuid=dispute.id,
            arbitrator_address=dispute.arbitrator_address,
            round_index=draw.round_index,
            phase_deadline=dispute.phase_deadline,
            has_committed=draw.committed_at is not None,
            has_revealed=draw.revealed_at is not None,
            agreement_id=dispute.milestone.agreement_id,
            milestone_index=dispute.milestone.milestone_index,
            amount_wei=str(int(dispute.milestone.amount_wei)),
        )
        is_active = (
                    dispute.state != "RESOLVED" and 
                    (draw.round_index == dispute.current_round or draw.round_index == dispute.current_round - 1)
                )
        (active if is_active else past).append(item)

    def urgency(item: DrawnDispute):
        return item.phase_deadline or item.reveal_deadline

    active.sort(key=urgency)
    past.sort(key=lambda item: item.reveal_deadline, reverse=True)
    return JurorDashboard(wallet_address=address, active_drawn_disputes=active, past_disputes=past)