"""Read APIs for agreements: the dashboard list and the agreement page (milestone timeline + deliverables)."""
from __future__ import annotations
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from app.api import schemas, views
from app.api.deps import CurrentUser, DbSession
from app.db.models import Agreement, ChainEvent, Milestone, MilestoneSubmission
from app.services.access import party_role, require_agreement_role

router = APIRouter(prefix="/api/v1/agreements", tags=["agreements"])

_AGREEMENT_LOAD = (
    selectinload(Agreement.client),
    selectinload(Agreement.contractor),
    selectinload(Agreement.milestones).selectinload(Milestone.dispute),
    selectinload(Agreement.milestones).selectinload(Milestone.submissions).selectinload(MilestoneSubmission.submitter),
)


def _derived_status(agreement: Agreement) -> str:
    states = {m.state for m in agreement.milestones}
    if not states:
        return "CREATED"
    if "DISPUTED" in states:
        return "IN_DISPUTE"
    if states & {"DEPOSITED", "SUBMITTED"}:
        return "ACTIVE"
    return "COMPLETED"


async def _load_agreement(db, agreement_id: UUID) -> Agreement:
    agreement = (await db.execute(
        select(Agreement).where(Agreement.id == agreement_id).options(*_AGREEMENT_LOAD)
    )).scalar_one_or_none()
    if agreement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agreement not found (it may not be indexed yet)")
    return agreement


async def _timeline(db, agreement_id: UUID) -> list[ChainEvent]:
    return list((await db.execute(
        select(ChainEvent).where(ChainEvent.agreement_id == agreement_id)
        .order_by(ChainEvent.block_number, ChainEvent.log_index)
    )).scalars())


@router.get("", response_model=schemas.AgreementList, summary="List the caller's agreements (client or contractor)")
async def list_agreements(
    user: CurrentUser,
    db: DbSession,
    role: Annotated[Literal["any", "client", "contractor"], Query()] = "any",
    status_filter: Annotated[Literal["CREATED", "ACTIVE", "IN_DISPUTE", "COMPLETED"] | None,
                             Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.AgreementList:
    if role == "client":
        condition = Agreement.client_id == user.id
    elif role == "contractor":
        condition = Agreement.contractor_id == user.id
    else:
        condition = or_(Agreement.client_id == user.id, Agreement.contractor_id == user.id)

    query = (select(Agreement).where(condition).options(*_AGREEMENT_LOAD)
             .order_by(Agreement.created_at.desc(), Agreement.onchain_agreement_id.desc()))
    if status_filter is None:
        total = (await db.execute(select(func.count()).select_from(Agreement).where(condition))).scalar_one()
        agreements = list((await db.execute(query.limit(limit).offset(offset))).scalars())
    else:
        # The status is derived from milestone states, so filter after loading (a user has few agreements).
        matching = [a for a in (await db.execute(query)).scalars() if _derived_status(a) == status_filter]
        total, agreements = len(matching), matching[offset:offset + limit]

    items = []
    for agreement in agreements:
        summary = views.agreement_summary(agreement, party_role(agreement, user))
        items.append(summary.model_copy(update={"status": _derived_status(agreement)}))
    return schemas.AgreementList(items=items, total=total, limit=limit, offset=offset)


@router.get("/{agreement_id}", response_model=schemas.AgreementDetail,
            summary="Agreement page: parties, milestone timeline, deliverables and disputes")
async def get_agreement(agreement_id: UUID, user: CurrentUser, db: DbSession) -> schemas.AgreementDetail:
    agreement = await _load_agreement(db, agreement_id)
    role = await require_agreement_role(db, agreement, user)
    detail = views.agreement_detail(agreement, role, await _timeline(db, agreement.id))
    return detail.model_copy(update={"status": _derived_status(agreement)})


@router.get("/{agreement_id}/milestones/{milestone_id}", response_model=schemas.MilestoneView,
            summary="One milestone with its deliverables, dispute and event timeline")
async def get_milestone(agreement_id: UUID, milestone_id: UUID, user: CurrentUser,
                        db: DbSession) -> schemas.MilestoneView:
    agreement = await _load_agreement(db, agreement_id)
    await require_agreement_role(db, agreement, user)
    milestone = next((m for m in agreement.milestones if m.id == milestone_id), None)
    if milestone is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone not found in this agreement")
    events = [e for e in await _timeline(db, agreement.id) if e.milestone_id == milestone.id]
    return views.milestone_view(milestone, events)