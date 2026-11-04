"""Dispute read APIs and spec endpoint 2: evidence submission (POST /api/v1/disputes/{dispute_id}/evidence)."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from app.api import schemas, views
from app.api.deps import CurrentUser, DbSession
from app.core.cid import cid_v0_to_bytes32
from app.db.models import Agreement, ChainEvent, Dispute, DisputeEvidence, JurorDraw, Milestone
from app.services.access import require_dispute_role
from app.services.ipfs import pin_json_to_ipfs

router = APIRouter(prefix="/api/v1/disputes", tags=["disputes"])

PinJson = Callable[..., Awaitable[str]]
_CID_V1 = re.compile(r"^b[a-z2-7]{58,}$")  # base32 CIDv1 (bafy..., bafk...)


def get_json_pinner() -> PinJson:
    """Dependency hook (overridden in tests) for pinning the ERC-1497 evidence JSON."""
    return pin_json_to_ipfs


def is_valid_cid(value: str) -> bool:
    try:
        cid_v0_to_bytes32(value)
        return True
    except ValueError:
        return bool(_CID_V1.match(value))


class EvidenceSubmission(BaseModel):
    """Spec request payload for POST /api/v1/disputes/{dispute_id}/evidence."""

    evidence_title: str = Field(min_length=1, max_length=255)
    evidence_summary: str = Field(min_length=1, max_length=10_000)
    file_cid: str = Field(min_length=1, max_length=68, description="CID of the evidence file (POST /api/v1/ipfs/upload)")

    @field_validator("evidence_title", "evidence_summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("file_cid")
    @classmethod
    def _cid(cls, value: str) -> str:
        value = value.strip()
        if not is_valid_cid(value):
            raise ValueError("must be an IPFS CID (CIDv0 'Qm...' or base32 CIDv1 'b...')")
        return value


class EvidenceResponse(BaseModel):
    """Spec response payload (200 OK), plus the ERC-1497 evidence document's URI."""

    evidence_id: UUID
    dispute_id: UUID
    ipfs_evidence_url: str
    timestamp: datetime
    erc1497_evidence_url: str | None = Field(
        default=None, description="ipfs:// URI of the ERC-1497 JSON ({name, description, fileURI})")


_DISPUTE_LOAD = (
    selectinload(Dispute.milestone).selectinload(Milestone.agreement).selectinload(Agreement.client),
    selectinload(Dispute.milestone).selectinload(Milestone.agreement).selectinload(Agreement.contractor),
    selectinload(Dispute.voting_rounds),
    selectinload(Dispute.juror_draws).selectinload(JurorDraw.juror),
)


async def _load_dispute(db, dispute_id: UUID) -> Dispute:
    dispute = (await db.execute(
        select(Dispute).where(Dispute.id == dispute_id).options(*_DISPUTE_LOAD)
    )).scalar_one_or_none()
    if dispute is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dispute not found (it may not be indexed yet)")
    return dispute


def _rounds(dispute: Dispute) -> list[schemas.RoundView]:
    draws_by_round: dict[int, list[JurorDraw]] = defaultdict(list)
    for draw in dispute.juror_draws:
        draws_by_round[draw.round_index].append(draw)
    rounds = []
    for rnd in dispute.voting_rounds:
        draws = draws_by_round.get(rnd.round_index, [])
        rounds.append(schemas.RoundView(
            round_index=rnd.round_index,
            drawn_juror_count=rnd.drawn_juror_count,
            commit_deadline=rnd.commit_deadline,
            reveal_deadline=rnd.reveal_deadline,
            appeal_deadline=rnd.appeal_deadline,
            appealed=bool(rnd.appealed),
            votes_committed=sum(draw.drawn_votes for draw in draws if draw.committed_at is not None),
            votes_revealed=sum(draw.drawn_votes for draw in draws if draw.revealed_at is not None),
            jurors=[schemas.JurorStatus(
                juror=d.juror.wallet_address,
                drawn_votes=d.drawn_votes,
                committed=d.committed_at is not None,
                revealed=d.revealed_at is not None,
                vote_choice=d.vote_choice if d.revealed_at is not None else None,
                slashed_amount=str(int(d.slashed_amount)) if d.slashed_amount is not None else None,
            ) for d in sorted(draws, key=lambda d: d.juror.wallet_address.lower())],
        ))
    return rounds


def _list_item(dispute: Dispute, role: str) -> schemas.DisputeListItem:
    milestone = dispute.milestone
    return schemas.DisputeListItem(
        **views.dispute_summary(dispute).model_dump(),
        court_name=views.court_name(dispute.subcourt_id),
        viewer_role=role,
        agreement_id=milestone.agreement_id,
        milestone_index=milestone.milestone_index,
        amount_wei=str(int(milestone.amount_wei)),
    )


@router.get("", response_model=schemas.DisputeList, summary="Disputes the caller is a party to or a juror in")
async def list_disputes(
    user: CurrentUser,
    db: DbSession,
    role: Annotated[Literal["any", "party", "juror"], Query()] = "any",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.DisputeList:
    as_party = (select(Dispute.id).join(Milestone, Dispute.milestone_id == Milestone.id)
                .join(Agreement, Milestone.agreement_id == Agreement.id)
                .where(or_(Agreement.client_id == user.id, Agreement.contractor_id == user.id)))
    as_juror = select(JurorDraw.dispute_id).where(JurorDraw.juror_id == user.id)
    if role == "party":
        condition = Dispute.id.in_(as_party)
    elif role == "juror":
        condition = Dispute.id.in_(as_juror)
    else:
        condition = or_(Dispute.id.in_(as_party), Dispute.id.in_(as_juror))

    total = (await db.execute(select(func.count()).select_from(Dispute).where(condition))).scalar_one()
    disputes = list((await db.execute(
        select(Dispute).where(condition).options(*_DISPUTE_LOAD)
        .order_by(Dispute.created_at.desc(), Dispute.arbitrator_dispute_id.desc()).limit(limit).offset(offset)
    )).scalars())
    juror_of = {d.dispute_id for d in (await db.execute(select(JurorDraw).where(JurorDraw.juror_id == user.id))).scalars()}

    items = []
    for dispute in disputes:
        agreement = dispute.milestone.agreement
        is_party = user.id in (agreement.client_id, agreement.contractor_id)
        viewer = ("client" if agreement.client_id == user.id else "contractor") if is_party else "juror"
        if viewer == "juror" and dispute.id not in juror_of:
            continue  # defensive: never list a dispute the caller cannot open
        items.append(_list_item(dispute, viewer))
    return schemas.DisputeList(items=items, total=total, limit=limit, offset=offset)


@router.get("/{dispute_id}", response_model=schemas.DisputeDetail,
            summary="Dispute page: status, deadlines, rounds, juror progress and timeline")
async def get_dispute(dispute_id: UUID, user: CurrentUser, db: DbSession) -> schemas.DisputeDetail:
    dispute = await _load_dispute(db, dispute_id)
    milestone = dispute.milestone
    agreement = milestone.agreement
    role = await require_dispute_role(db, dispute, agreement, user)
    evidence_count = (await db.execute(
        select(func.count()).select_from(DisputeEvidence).where(DisputeEvidence.dispute_id == dispute.id)
    )).scalar_one()
    events = list((await db.execute(
        select(ChainEvent).where(ChainEvent.dispute_id == dispute.id)
        .order_by(ChainEvent.block_number, ChainEvent.log_index)
    )).scalars())
    return schemas.DisputeDetail(
        **views.dispute_summary(dispute).model_dump(),
        chain_id=dispute.chain_id,
        court_name=views.court_name(dispute.subcourt_id),
        viewer_role=role,
        agreement_id=agreement.id,
        onchain_agreement_id=int(agreement.onchain_agreement_id) if agreement.onchain_agreement_id is not None else None,
        milestone_id=milestone.id,
        milestone_index=milestone.milestone_index,
        amount_wei=str(int(milestone.amount_wei)),
        deliverable_cid=milestone.submission_ipfs_hash,
        client=views.user_public(agreement.client),
        contractor=views.user_public(agreement.contractor),
        evidence_count=evidence_count,
        rounds=_rounds(dispute),
        timeline=[views.timeline_event(e) for e in events],
    )


@router.get("/{dispute_id}/rounds", response_model=list[schemas.RoundView],
            summary="Voting rounds with deadlines and per-juror commit/reveal status")
async def get_rounds(dispute_id: UUID, user: CurrentUser, db: DbSession) -> list[schemas.RoundView]:
    dispute = await _load_dispute(db, dispute_id)
    await require_dispute_role(db, dispute, dispute.milestone.agreement, user)
    return _rounds(dispute)


@router.get("/{dispute_id}/evidence", response_model=list[schemas.EvidenceView],
            summary="Evidence submitted by the parties (oldest first)")
async def list_evidence(dispute_id: UUID, user: CurrentUser, db: DbSession) -> list[schemas.EvidenceView]:
    dispute = await _load_dispute(db, dispute_id)
    agreement = dispute.milestone.agreement
    await require_dispute_role(db, dispute, agreement, user)
    rows = (await db.execute(
        select(DisputeEvidence).where(DisputeEvidence.dispute_id == dispute.id)
        .options(selectinload(DisputeEvidence.submitter)).order_by(DisputeEvidence.submitted_at, DisputeEvidence.id)
    )).scalars()
    result = []
    for row in rows:
        if row.submitter_id == agreement.client_id:
            submitter_role = "client"
        elif row.submitter_id == agreement.contractor_id:
            submitter_role = "contractor"
        else:
            submitter_role = "other"
        result.append(schemas.EvidenceView(
            id=row.id, title=row.title, description=row.description, file_cid=row.ipfs_hash,
            ipfs_evidence_url=f"ipfs://{row.ipfs_hash}", evidence_json_cid=row.evidence_json_cid,
            submitted_by=row.submitter.wallet_address, submitter_role=submitter_role, submitted_at=row.submitted_at,
        ))
    return result


@router.post(
    "/{dispute_id}/evidence",
    response_model=EvidenceResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit evidence for a dispute (client or contractor only)",
    responses={403: {"description": "Caller is not a party"}, 404: {"description": "Unknown dispute"},
               409: {"description": "Dispute already resolved"}},
)
async def submit_evidence(
    dispute_id: UUID,
    body: EvidenceSubmission,
    user: CurrentUser,
    db: DbSession,
    pin_json: Annotated[PinJson, Depends(get_json_pinner)],
) -> EvidenceResponse:
    dispute = await _load_dispute(db, dispute_id)
    agreement = dispute.milestone.agreement
    if user.id not in (agreement.client_id, agreement.contractor_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the client and the contractor can submit evidence")
    if dispute.state == "RESOLVED":
        raise HTTPException(status.HTTP_409_CONFLICT, "The dispute is resolved; evidence is closed")

    # ERC-1497 evidence document, so jurors' tools (and an on-chain Evidence event) can reference one URI.
    evidence_json: dict[str, Any] = {
        "name": body.evidence_title,
        "description": body.evidence_summary,
        "fileURI": f"/ipfs/{body.file_cid}",
    }
    json_cid = await pin_json(evidence_json, name=f"evidence-{dispute.id}-{body.evidence_title}"[:255])

    submitted_at = datetime.now(timezone.utc)
    row = DisputeEvidence(
        dispute_id=dispute.id,
        submitter_id=user.id,
        ipfs_hash=body.file_cid,
        title=body.evidence_title,
        description=body.evidence_summary,
        evidence_json_cid=json_cid,
        submitted_at=submitted_at,
    )
    db.add(row)
    await db.commit()
    return EvidenceResponse(
        evidence_id=row.id,
        dispute_id=dispute.id,
        ipfs_evidence_url=f"ipfs://{body.file_cid}",
        timestamp=submitted_at,
        erc1497_evidence_url=f"ipfs://{json_cid}",
    )