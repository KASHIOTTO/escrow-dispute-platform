"""Orders: the off-chain side of an agreement.

An order is negotiated here (request or custom offer, accept, milestone proposals) and executed on-chain: the
client funds each agreed milestone through MilestoneEscrow, and the indexer links the resulting agreement back to
the order through the AgreementReference event. A milestone therefore has two layers:

* `order_milestones.status`: PROPOSED -> AGREED (or DECLINED / WITHDRAWN), owned by this module;
* the escrow state of the funded milestone (DEPOSITED, SUBMITTED, APPROVED, ...), mirrored by the indexer.

`state` in the API is the escrow state once funded, otherwise the off-chain status.
"""
from __future__ import annotations
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.api import views
from app.db.models import (
    Agreement, ChainEvent, Dispute, Milestone, MilestoneSubmission, Order, OrderEvent, OrderMilestone, Review,
    Service, User,
)
from app.marketplace import courts, taxonomy

OPEN_STATUSES = frozenset({"REQUESTED", "OFFERED", "ACCEPTED", "ACTIVE"})
NEGOTIATING = frozenset({"REQUESTED", "OFFERED"})
TERMINAL_STATES = frozenset({"APPROVED", "REFUNDED", "RESOLVED"})
MAX_MILESTONES = 100  # MilestoneEscrow.MAX_MILESTONES
RULINGS = {1: "Refund the client", 2: "Pay the contractor", 3: "Split the payment"}


def order_ref(order_id: uuid.UUID) -> str:
    """bytes32 passed to MilestoneEscrow.openOrder: the order's UUID, left-padded with zeros."""
    return "0x" + (b"\x00" * 16 + order_id.bytes).hex()


def order_id_from_ref(ref: bytes) -> uuid.UUID | None:
    ref = bytes(ref)
    if len(ref) != 32 or any(ref[:16]) or not any(ref[16:]):
        return None
    return uuid.UUID(bytes=ref[16:])


def role_of(order: Order, user: User) -> str | None:
    if order.client_id == user.id:
        return "client"
    if order.contractor_id == user.id:
        return "contractor"
    return None


def counterparty_id(order: Order, user: User) -> uuid.UUID:
    return order.contractor_id if order.client_id == user.id else order.client_id


def initiator_id(order: Order) -> uuid.UUID:
    return order.client_id if order.initiated_by == "client" else order.contractor_id


ORDER_LOAD = (
    selectinload(Order.client), selectinload(Order.contractor), selectinload(Order.service),
    selectinload(Order.milestones),
    selectinload(Order.agreement).selectinload(Agreement.milestones).selectinload(Milestone.dispute),
    selectinload(Order.agreement).selectinload(Agreement.milestones).selectinload(Milestone.submissions)
    .selectinload(MilestoneSubmission.submitter),
)


async def load_order(session: AsyncSession, order_id: uuid.UUID) -> Order | None:
    return (await session.execute(
        select(Order).where(Order.id == order_id).options(*ORDER_LOAD).execution_options(populate_existing=True)
    )).scalar_one_or_none()


def record_event(session: AsyncSession, order: Order, actor: User | None, type: str,
                 data: dict[str, Any] | None = None) -> None:
    session.add(OrderEvent(order_id=order.id, actor_id=actor.id if actor else None, type=type, data=data or {},
                           created_at=datetime.now(timezone.utc)))


def live_update(order: Order, client: User, contractor: User) -> dict[str, Any]:
    return {"type": "order_update", "order_id": str(order.id), "status": order.status,
            "participants": [client.wallet_address, contractor.wallet_address]}


# --------------------------------------------------------------------------------------------- milestones
def onchain_by_position(order: Order) -> dict[int, Milestone]:
    if order.agreement is None:
        return {}
    return {m.milestone_index: m for m in order.agreement.milestones}


def milestone_state(item: OrderMilestone, onchain: Milestone | None) -> str:
    return onchain.state if onchain is not None else item.status


def dispute_phase(dispute: Dispute, rounds: Iterable[Any], now: datetime | None = None) -> tuple[str, datetime | None]:
    """Phase by the clock, not by the last keeper announcement: COMMIT, REVEAL, APPEAL, EXECUTION or RESOLVED."""
    if dispute.state == "RESOLVED":
        return "RESOLVED", None
    rounds = sorted(rounds, key=lambda r: r.round_index)
    if not rounds:
        return "WAITING", None
    current = rounds[-1]
    # Contracts compare whole-second block timestamps with `>`: a phase has only really started one full second
    # after its deadline, so the switch is reported a second late rather than a moment too early.
    now = (now or datetime.now(timezone.utc)) - timedelta(seconds=1)
    if now <= current.commit_deadline:
        return "COMMIT", current.commit_deadline
    if now <= current.reveal_deadline:
        return "REVEAL", current.reveal_deadline
    if current.appeal_deadline is not None and now <= current.appeal_deadline:
        return "APPEAL", current.appeal_deadline
    return "EXECUTION", None


def _dispute_brief(dispute: Dispute | None) -> dict[str, Any] | None:
    if dispute is None:
        return None
    return {"id": str(dispute.id), "state": dispute.state, "current_round": dispute.current_round,
            "winning_ruling": dispute.winning_ruling,
            "arbitrator_dispute_id": int(dispute.arbitrator_dispute_id)
            if dispute.arbitrator_dispute_id is not None else None,
            "phase_deadline": dispute.phase_deadline.isoformat() if dispute.phase_deadline else None}


def milestone_view(item: OrderMilestone, onchain: Milestone | None, users: dict[uuid.UUID, User],
                   review_period: int) -> dict[str, Any]:
    chain: dict[str, Any] | None = None
    if onchain is not None:
        settle_at: datetime | None = None
        if onchain.state == "DEPOSITED":
            settle_at = onchain.deadline
        elif onchain.state == "SUBMITTED" and onchain.submitted_at is not None:
            settle_at = onchain.submitted_at + timedelta(seconds=review_period)
        chain = {
            "milestone_id": str(onchain.id), "amount_wei": str(int(onchain.amount_wei)),
            "deadline": onchain.deadline.isoformat() if onchain.deadline else None,
            "submitted_at": onchain.submitted_at.isoformat() if onchain.submitted_at else None,
            "settle_at": settle_at.isoformat() if settle_at else None,
            "submission_cid": onchain.submission_ipfs_hash,
            "deliverables": [views.deliverable(s, onchain).model_dump(mode="json") for s in onchain.submissions],
            "dispute": _dispute_brief(onchain.dispute),
        }
    proposer = users.get(item.proposed_by_id) if item.proposed_by_id else None
    return {
        "id": str(item.id), "position": item.position, "title": item.title, "description": item.description,
        "amount_wei": str(int(item.amount_wei)), "delivery_days": item.delivery_days, "status": item.status,
        "state": milestone_state(item, onchain), "proposed_by": proposer.wallet_address if proposer else None,
        "created_at": item.created_at.isoformat() if item.created_at else None, "onchain": chain,
    }


# ----------------------------------------------------------------------------------------------- status
def refresh_status(order: Order, onchain: dict[int, Milestone]) -> str | None:
    """Close an active order once nothing is left to do. Returns the new status when it changed."""
    if order.status != "ACTIVE" or not onchain:
        return None
    if any(m.state not in TERMINAL_STATES for m in onchain.values()):
        return None
    for item in order.milestones:
        if item.status in ("PROPOSED", "AGREED") and item.position not in onchain:
            return None  # an agreed milestone still waits for funding, or a proposal for an answer
    now = datetime.now(timezone.utc)
    paid_out = any(m.state in ("APPROVED", "RESOLVED") for m in onchain.values())
    order.closed_at = now
    if paid_out:
        order.status = "COMPLETED"
        order.completed_at = order.completed_at or now
    else:
        order.status = "CANCELLED"
        order.close_reason = "Every funded milestone was refunded"
    return order.status


def effective_status(order: Order, onchain: dict[int, Milestone]) -> str:
    if order.status == "ACTIVE" and any(m.state == "DISPUTED" for m in onchain.values()):
        return "IN_DISPUTE"
    return order.status


def totals(order: Order, onchain: dict[int, Milestone]) -> dict[str, str]:
    live = [m for m in order.milestones if m.status in ("PROPOSED", "AGREED")]
    agreed = sum(int(onchain[m.position].amount_wei) if m.position in onchain else int(m.amount_wei) for m in live)
    in_escrow = sum(int(m.amount_wei) for m in onchain.values() if m.state in ("DEPOSITED", "SUBMITTED", "DISPUTED"))
    released = sum(int(m.amount_wei) for m in onchain.values() if m.state == "APPROVED")
    refunded = sum(int(m.amount_wei) for m in onchain.values() if m.state == "REFUNDED")
    ruled = sum(int(m.amount_wei) for m in onchain.values() if m.state == "RESOLVED")
    return {"total_wei": str(agreed), "in_escrow_wei": str(in_escrow), "released_wei": str(released),
            "refunded_wei": str(refunded), "ruled_wei": str(ruled)}


# ----------------------------------------------------------------------------------------- serialisation
def _service_brief(service: Service | None) -> dict[str, Any] | None:
    if service is None:
        return None
    images = list(service.images or [])
    return {"id": str(service.id), "title": service.title, "cover_cid": images[0] if images else None}


def order_summary(order: Order, viewer: User | None, *, unread: int = 0) -> dict[str, Any]:
    onchain = onchain_by_position(order)
    court = courts.court(order.court_key) or courts.court_by_address(order.arbitrator_address)
    live = [m for m in order.milestones if m.status in ("PROPOSED", "AGREED")]
    done = [m for m in live if m.position in onchain and onchain[m.position].state in TERMINAL_STATES]
    deadlines = [onchain[m.position].deadline for m in live
                 if m.position in onchain and onchain[m.position].state == "DEPOSITED"]
    role = role_of(order, viewer) if viewer is not None else None
    return {
        "id": str(order.id), "order_number": order.order_number, "title": order.title, "status": order.status,
        "effective_status": effective_status(order, onchain), "role": role, "initiated_by": order.initiated_by,
        "package_tier": order.package_tier, "category_slug": order.category_slug,
        "category_name": taxonomy.category_name(order.category_slug) if order.category_slug else None,
        "court": {"key": court.key, "name": court.name, "address": court.address} if court else None,
        "arbitrator_address": order.arbitrator_address, "chain_id": order.chain_id,
        "client": views.user_card(order.client), "contractor": views.user_card(order.contractor),
        "service": _service_brief(order.service), "totals": totals(order, onchain),
        "milestone_count": len(live), "milestones_done": len(done),
        "milestone_states": [milestone_state(m, onchain.get(m.position)) for m in live],
        "next_deadline": min(deadlines).isoformat() if deadlines else None,
        "awaiting_funding": any(m.status == "AGREED" and m.position not in onchain for m in order.milestones)
        and order.status in ("ACCEPTED", "ACTIVE"),
        "unread": unread,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "accepted_at": order.accepted_at.isoformat() if order.accepted_at else None,
        "started_at": order.started_at.isoformat() if order.started_at else None,
        "completed_at": order.completed_at.isoformat() if order.completed_at else None,
        "closed_at": order.closed_at.isoformat() if order.closed_at else None,
        "close_reason": order.close_reason,
    }


async def order_detail(session: AsyncSession, order: Order, viewer: User, role: str, review_period: int,
                       *, conversation_id: uuid.UUID | None = None, unread: int = 0) -> dict[str, Any]:
    onchain = onchain_by_position(order)
    user_ids = {order.client_id, order.contractor_id, *(m.proposed_by_id for m in order.milestones)}
    events = list((await session.execute(
        select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.created_at, OrderEvent.id)
    )).scalars())
    user_ids.update(e.actor_id for e in events)
    users = {u.id: u for u in (await session.execute(
        select(User).where(User.id.in_({i for i in user_ids if i is not None})))).scalars()}

    timeline: list[dict[str, Any]] = [{
        "source": "order", "event": e.type, "at": e.created_at.isoformat() if e.created_at else None,
        "actor": users[e.actor_id].wallet_address if e.actor_id in users else None, "data": e.data or {},
    } for e in events]
    if order.agreement_id is not None:
        chain_events = (await session.execute(
            select(ChainEvent).where(ChainEvent.agreement_id == order.agreement_id)
            .order_by(ChainEvent.block_number, ChainEvent.log_index)
        )).scalars()
        index_of = {m.id: m.milestone_index for m in onchain.values()}
        for event in chain_events:
            timeline.append({
                "source": "chain", "event": event.event_name,
                "at": event.block_timestamp.isoformat() if event.block_timestamp else None,
                "tx_hash": event.tx_hash, "block_number": event.block_number,
                "milestone_position": index_of.get(event.milestone_id), "data": event.payload or {},
            })
    # Block timestamps are whole seconds: within one second, what was agreed here comes before what it caused
    # on-chain. (Python's sort is stable, so each source keeps its own order.)
    timeline.sort(key=lambda item: ((item["at"] or "")[:19], item["source"] != "order"))

    reviews = list((await session.execute(
        select(Review).where(Review.order_id == order.id).options(selectinload(Review.reviewer))
        .order_by(Review.created_at)
    )).scalars())
    reviewed = any(r.reviewer_id == viewer.id for r in reviews)
    agreement = order.agreement
    return {
        **order_summary(order, viewer if role != "juror" else None, unread=unread),
        "role": role, "requirements": order.requirements,
        "order_ref": order_ref(order.id), "meta_evidence_cid": order.meta_evidence_cid,
        "meta_evidence_uri": f"/ipfs/{order.meta_evidence_cid}" if order.meta_evidence_cid else None,
        "agreement": {
            "id": str(agreement.id),
            "onchain_agreement_id": int(agreement.onchain_agreement_id)
            if agreement.onchain_agreement_id is not None else None,
        } if agreement is not None else None,
        "milestones": [milestone_view(m, onchain.get(m.position), users, review_period) for m in order.milestones],
        "review_period_seconds": review_period,
        "conversation_id": str(conversation_id) if conversation_id else None,
        "timeline": timeline,
        "reviews": [{
            "id": str(r.id), "rating": r.rating, "comment": r.comment, "reviewer_role": r.reviewer_role,
            "reviewer": views.user_card(r.reviewer), "created_at": r.created_at.isoformat() if r.created_at else None,
        } for r in reviews],
        "can_review": role in ("client", "contractor") and order.status == "COMPLETED" and not reviewed,
    }


# ----------------------------------------------------------------------------------------- meta-evidence
def meta_evidence(order: Order, client: User, contractor: User) -> dict[str, Any]:
    """ERC-1497 MetaEvidence: what jurors are asked and what the parties agreed, fixed when the order is accepted."""
    court = courts.court(order.court_key) or courts.court_by_address(order.arbitrator_address)
    return {
        "title": f"Pact order #{order.order_number}: {order.title}",
        "description": order.requirements or order.title,
        "question": "Was the disputed milestone delivered as agreed?",
        "category": taxonomy.category_name(order.category_slug) if order.category_slug else "General",
        "rulingOptions": {
            "type": "single-select",
            "titles": [RULINGS[1], RULINGS[2], RULINGS[3]],
            "descriptions": [
                "The deliverable does not meet the agreed terms: return the milestone's funds to the client.",
                "The deliverable meets the agreed terms: release the milestone's funds to the contractor.",
                "Both sides are partly right: split the milestone's funds evenly.",
            ],
        },
        "aliases": {client.wallet_address: "Client", contractor.wallet_address: "Contractor"},
        "pact": {
            "order_id": str(order.id), "order_number": order.order_number, "package": order.package_tier,
            "court": court.name if court else None,
            "milestones": [{"position": m.position, "title": m.title, "description": m.description,
                            "amount_wei": str(int(m.amount_wei)), "delivery_days": m.delivery_days}
                           for m in order.milestones if m.status == "AGREED"],
        },
    }
