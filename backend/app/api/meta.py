"""Site-wide read endpoints: deployment config, courts, indexer status, and the signed-in user's dashboard."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter
from sqlalchemy import func, or_, select
from app.api.deps import CurrentUser, DbSession
from app.chain import reader
from app.core import config
from app.db.models import ChainCursor, Dispute, JurorDraw, Notification, Order, Review, Service
from app.marketplace import courts
from app.services import chat, orders as order_service

router = APIRouter(prefix="/api/v1", tags=["site"])


@router.get("/config", summary="Deployment the frontend talks to: chain, contract addresses, courts")
async def site_config() -> dict[str, Any]:
    return {
        "name": "Pact", "chain_id": config.chain_id(), "escrow_address": config.escrow_address(),
        "jury_token_address": config.jury_token_address(), "demo_mode": config.demo_mode(),
        "review_period_seconds": await reader.review_period_seconds(),
        "rulings": order_service.RULINGS,
        "courts": [{"key": c.key, "name": c.name, "address": c.address} for c in courts.courts()],
    }


@router.get("/courts", summary="Courts with their categories and on-chain parameters")
async def list_courts(db: DbSession) -> list[dict[str, Any]]:
    counts = {address: (total, open_) for address, total, open_ in (await db.execute(
        select(Dispute.arbitrator_address, func.count(),
               func.count().filter(Dispute.state != "RESOLVED")).group_by(Dispute.arbitrator_address)
    )).all()}
    result = []
    for court in courts.courts():
        total, open_ = counts.get(court.address, (0, 0))
        result.append({
            "key": court.key, "name": court.name, "description": court.description, "address": court.address,
            "categories": [{"slug": c.slug, "name": c.name} for c in court.categories],
            "parameters": await reader.court_parameters(court.address),
            "disputes_total": total, "disputes_open": open_,
        })
    return result


@router.get("/chain/status", summary="How far the indexer has mirrored the chain")
async def chain_status(db: DbSession) -> dict[str, Any]:
    cursor = (await db.execute(
        select(ChainCursor).order_by(ChainCursor.updated_at.desc()).limit(1))).scalar_one_or_none()
    head = await reader.head_block()
    indexed = cursor.block_number if cursor is not None else None
    return {"chain_id": config.chain_id(), "head_block": head, "indexed_block": indexed,
            "lag": head - indexed if head is not None and indexed is not None else None,
            "updated_at": cursor.updated_at.isoformat() if cursor is not None and cursor.updated_at else None}


@router.get("/me/summary", summary="Badge counts for the header")
async def my_summary(user: CurrentUser, db: DbSession) -> dict[str, Any]:
    unread_notifications = (await db.execute(
        select(func.count()).select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None), Notification.type != "message")
    )).scalar_one()
    open_orders = (await db.execute(
        select(func.count()).select_from(Order)
        .where(or_(Order.client_id == user.id, Order.contractor_id == user.id),
               Order.status.in_(order_service.OPEN_STATUSES))
    )).scalar_one()
    jury_duty = (await db.execute(
        select(func.count(func.distinct(JurorDraw.dispute_id))).join(Dispute, Dispute.id == JurorDraw.dispute_id)
        .where(JurorDraw.juror_id == user.id, Dispute.state != "RESOLVED",
               JurorDraw.round_index == Dispute.current_round)
    )).scalar_one()
    return {"unread_notifications": unread_notifications, "unread_messages": await chat.total_unread(db, user),
            "open_orders": open_orders, "jury_duty": jury_duty}


@router.get("/dashboard", summary="Seller and buyer overview: earnings, spending, orders needing attention")
async def dashboard(user: CurrentUser, db: DbSession) -> dict[str, Any]:
    orders = (await db.execute(
        select(Order).where(or_(Order.client_id == user.id, Order.contractor_id == user.id))
        .options(*order_service.ORDER_LOAD).order_by(Order.created_at.desc())
    )).scalars().all()

    def side(role: str) -> dict[str, Any]:
        mine = [o for o in orders if order_service.role_of(o, user) == role]
        in_escrow = released = refunded = 0
        for order in mine:
            for milestone in order_service.onchain_by_position(order).values():
                amount = int(milestone.amount_wei)
                if milestone.state in ("DEPOSITED", "SUBMITTED", "DISPUTED"):
                    in_escrow += amount
                elif milestone.state == "APPROVED":
                    released += amount
                elif milestone.state == "REFUNDED":
                    refunded += amount
        return {
            "orders_total": len(mine),
            "orders_pending": sum(o.status in ("REQUESTED", "OFFERED", "ACCEPTED") for o in mine),
            "orders_active": sum(o.status == "ACTIVE" for o in mine),
            "orders_completed": sum(o.status == "COMPLETED" for o in mine),
            "in_escrow_wei": str(in_escrow), "released_wei": str(released), "refunded_wei": str(refunded),
        }

    # What needs the caller's attention, most urgent first.
    todo: list[dict[str, Any]] = []
    for order in orders:
        role = order_service.role_of(order, user)
        onchain = order_service.onchain_by_position(order)
        base = {"order_id": str(order.id), "order_number": order.order_number, "title": order.title}
        if order.status in order_service.NEGOTIATING and order_service.initiator_id(order) != user.id:
            todo.append({**base, "action": "answer", "label": "Answer this request" if role == "contractor"
                         else "Answer this offer"})
        for item in order.milestones:
            chain = onchain.get(item.position)
            if order.status not in ("ACCEPTED", "ACTIVE"):
                continue
            if item.status == "PROPOSED" and item.proposed_by_id != user.id:
                todo.append({**base, "action": "milestone", "label": f"Answer the proposed milestone “{item.title}”"})
            elif item.status == "AGREED" and chain is None and role == "client":
                todo.append({**base, "action": "fund", "label": f"Fund “{item.title}”"})
            elif chain is not None and chain.state == "DEPOSITED" and role == "contractor":
                todo.append({**base, "action": "deliver", "label": f"Deliver “{item.title}”",
                             "deadline": chain.deadline.isoformat()})
            elif chain is not None and chain.state == "SUBMITTED" and role == "client":
                todo.append({**base, "action": "review", "label": f"Review the delivery of “{item.title}”"})
            elif chain is not None and chain.state == "DISPUTED":
                todo.append({**base, "action": "dispute", "label": f"Dispute open on “{item.title}”",
                             "dispute_id": str(chain.dispute.id) if chain.dispute else None})
        if order.status == "COMPLETED":
            reviewed = (await db.execute(select(func.count()).select_from(Review).where(
                Review.order_id == order.id, Review.reviewer_id == user.id))).scalar_one()
            if not reviewed:
                todo.append({**base, "action": "rate", "label": "Leave a review"})

    listings = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Service.rating_sum), 0),
               func.coalesce(func.sum(Service.rating_count), 0)).where(Service.seller_id == user.id)
    )).one()
    return {
        "as_client": side("client"), "as_contractor": side("contractor"), "todo": todo[:30],
        "listings": {"count": listings[0],
                     "rating": round(listings[1] / listings[2], 2) if listings[2] else None,
                     "rating_count": listings[2]},
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
