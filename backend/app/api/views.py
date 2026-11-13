"""ORM -> response-model conversion shared by the read APIs."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Iterable
from app.api import schemas
from app.core.config import env_int_map
from app.marketplace import courts as court_registry
from app.db.models import Agreement, ChainEvent, Dispute, Milestone, MilestoneSubmission, User

ACTIVE_MILESTONE_STATES = frozenset({"DEPOSITED", "SUBMITTED"})


def ipfs_url(cid: str | None) -> str | None:
    return f"ipfs://{cid}" if cid else None


def court_name(subcourt_id: int, arbitrator_address: str | None = None) -> str:
    """Name of the court hearing a dispute: the registered court for the arbitrator, else the COURT_NAMES map."""
    registered = court_registry.court_by_address(arbitrator_address)
    if registered is not None:
        return registered.name
    names = env_int_map("COURT_NAMES", "0:General Court")
    return names.get(subcourt_id, f"Subcourt #{subcourt_id}")


def short_address(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def display_name(user: User) -> str:
    return user.display_name or user.username or short_address(user.wallet_address)


def user_public(user: User) -> schemas.UserPublic:
    return schemas.UserPublic(
        wallet_address=user.wallet_address, username=user.username, id=user.id, display_name=user.display_name,
        name=display_name(user), avatar_cid=user.avatar_cid, headline=user.headline, country=user.country,
        is_seller=bool(user.is_seller), created_at=user.created_at, last_seen_at=user.last_seen_at,
    )


def user_card(user: User) -> dict:
    """JSON-ready public card (used inside the marketplace responses, which are plain dicts)."""
    return user_public(user).model_dump(mode="json")


def user_profile(user: User) -> schemas.UserProfile:
    return schemas.UserProfile(
        **user_public(user).model_dump(), email=user.email, bio=user.bio, website=user.website,
        languages=list(user.languages or []), skills=list(user.skills or []), education=list(user.education or []),
        certifications=list(user.certifications or []), has_password=bool(user.password_hash),
        onboarded=user.onboarded_at is not None, is_demo=bool(user.is_demo),
    )


def timeline_event(event: ChainEvent) -> schemas.TimelineEvent:
    return schemas.TimelineEvent(event=event.event_name, block_number=event.block_number,
                                 block_timestamp=event.block_timestamp, tx_hash=event.tx_hash,
                                 contract_address=event.contract_address, data=event.payload or {})


def deliverable(submission: MilestoneSubmission, milestone: Milestone) -> schemas.Deliverable:
    return schemas.Deliverable(
        id=submission.id,
        title=submission.title,
        description=submission.description,
        attachment_cid=submission.attachment_cid,
        ipfs_url=f"ipfs://{submission.attachment_cid}",
        original_filename=submission.original_filename,
        content_type=submission.content_type,
        size_bytes=submission.size_bytes,
        submitted_by=submission.submitter.wallet_address,
        submitted_at=submission.created_at,
        anchored_on_chain=submission.attachment_cid == milestone.submission_ipfs_hash,
    )


def dispute_summary(dispute: Dispute) -> schemas.DisputeSummary:
    return schemas.DisputeSummary(
        id=dispute.id,
        arbitrator_address=dispute.arbitrator_address,
        arbitrator_dispute_id=int(dispute.arbitrator_dispute_id) if dispute.arbitrator_dispute_id is not None else None,
        state=dispute.state,
        current_round=dispute.current_round,
        phase_deadline=dispute.phase_deadline,
        winning_ruling=dispute.winning_ruling,
        created_at=dispute.created_at,
    )


def milestone_view(milestone: Milestone, events: Iterable[ChainEvent]) -> schemas.MilestoneView:
    return schemas.MilestoneView(
        id=milestone.id,
        milestone_index=milestone.milestone_index,
        title=milestone.title,
        amount_wei=str(int(milestone.amount_wei)),
        deadline=milestone.deadline,
        state=milestone.state,
        submission_ipfs_hash=milestone.submission_ipfs_hash,
        submission_ipfs_url=ipfs_url(milestone.submission_ipfs_hash),
        deliverables=[deliverable(s, milestone) for s in milestone.submissions],
        dispute=dispute_summary(milestone.dispute) if milestone.dispute is not None else None,
        timeline=[timeline_event(e) for e in events],
    )


def agreement_summary(agreement: Agreement, role: str) -> schemas.AgreementSummary:
    milestones = list(agreement.milestones)
    pending = [m.deadline for m in milestones if m.state in ACTIVE_MILESTONE_STATES]
    return schemas.AgreementSummary(
        id=agreement.id,
        chain_id=agreement.chain_id,
        onchain_agreement_id=int(agreement.onchain_agreement_id) if agreement.onchain_agreement_id is not None else None,
        title=agreement.title,
        status=agreement.status,
        role=role,
        client=user_public(agreement.client),
        contractor=user_public(agreement.contractor),
        arbitrator_address=agreement.arbitrator_address,
        created_at=agreement.created_at,
        milestone_count=len(milestones),
        total_amount_wei=str(sum(int(m.amount_wei) for m in milestones)),
        milestone_states=dict(Counter(m.state for m in milestones)),
        next_deadline=min(pending) if pending else None,
    )


def agreement_detail(agreement: Agreement, role: str, events: list[ChainEvent]) -> schemas.AgreementDetail:
    by_milestone: dict[object, list[ChainEvent]] = defaultdict(list)
    agreement_level: list[ChainEvent] = []
    for event in events:
        if event.milestone_id is not None:
            by_milestone[event.milestone_id].append(event)
        else:
            agreement_level.append(event)
    summary = agreement_summary(agreement, role)
    return schemas.AgreementDetail(
        **summary.model_dump(),
        milestones=[milestone_view(m, by_milestone.get(m.id, [])) for m in agreement.milestones],
        timeline=[timeline_event(e) for e in agreement_level],
    )