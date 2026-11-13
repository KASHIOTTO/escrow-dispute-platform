"""Orders: request a listing or send a custom offer, agree, add milestones, and review.

Money never moves here. After an order is accepted the client funds each agreed milestone on-chain
(MilestoneEscrow.openOrder for the first, fundMilestone for later ones); the indexer links the agreement to the
order and mirrors every state change back into these responses.
"""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from app.api import views
from app.api.deps import CurrentUser, DbSession
from app.api.users import find_user
from app.chain import reader
from app.core import config
from app.db.models import Order, OrderMilestone, Review, Service, User
from app.marketplace import courts, taxonomy
from app.services import chat, notify, orders as order_service
from app.services.access import is_juror_for_agreement
from app.services.ipfs import pin_json_to_ipfs

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])

PinJson = Callable[..., Awaitable[str]]


def get_meta_pinner() -> PinJson:
    """Dependency hook (overridden in tests) for pinning the ERC-1497 meta-evidence JSON."""
    return pin_json_to_ipfs


class MilestoneInput(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=3000)
    amount_wei: str = Field(description="Amount in wei, as a decimal string")
    delivery_days: int = Field(ge=1, le=365, description="Days the contractor has after the milestone is funded")

    @field_validator("title", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("amount_wei")
    @classmethod
    def _amount(cls, value: str) -> str:
        if not value.isdigit() or int(value) <= 0 or int(value) >= 10**30:
            raise ValueError("must be a positive whole number of wei")
        return str(int(value))


class OrderRequest(BaseModel):
    """A client orders a listing. Without `milestones` the whole package is one milestone."""

    service_id: UUID
    package_tier: Literal["basic", "standard", "premium"] = "basic"
    requirements: str = Field(min_length=1, max_length=5000)
    milestones: list[MilestoneInput] | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("requirements")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("tell the contractor what you need")
        return value.strip()


class OfferRequest(BaseModel):
    """A contractor sends a custom offer to a client (from a conversation)."""

    client: str = Field(description="The client's username or wallet address")
    title: str = Field(min_length=4, max_length=160)
    description: str = Field(min_length=1, max_length=5000)
    service_id: UUID | None = None
    category_slug: str | None = None
    milestones: list[MilestoneInput] = Field(min_length=1, max_length=20)

    @field_validator("title", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class Reason(BaseModel):
    reason: str = Field(default="", max_length=1000)


class RevisionRequest(BaseModel):
    milestone_position: int = Field(ge=1, le=order_service.MAX_MILESTONES)
    message: str = Field(min_length=1, max_length=3000)


class ReviewInput(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=3000)


# ------------------------------------------------------------------------------------------------ helpers
async def _load(db, order_id: UUID) -> Order:
    order = await order_service.load_order(db, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return order


async def _party(db, order_id: UUID, user: User) -> tuple[Order, str]:
    order = await _load(db, order_id)
    role = order_service.role_of(order, user)
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the client and the contractor can do this")
    return order, role


def _other(order: Order, user: User) -> User:
    return order.contractor if order.client_id == user.id else order.client


async def _respond(db, order: Order, user: User, role: str) -> dict[str, Any]:
    conversation = await chat.order_conversation(db, order)
    await db.commit()
    fresh = await _load(db, order.id)
    unread = (await chat.unread_counts(db, user, [conversation.id])).get(conversation.id, 0)
    return await order_service.order_detail(db, fresh, user, role, await reader.review_period_seconds(),
                                            conversation_id=conversation.id, unread=unread)


def _money(wei: int | str) -> str:
    value = int(wei) / 10**18
    return f"{value:.4f}".rstrip("0").rstrip(".") + " ETH"


async def _system(db, order: Order, body: str, data: dict[str, Any]) -> dict[str, Any] | None:
    conversation = await chat.order_conversation(db, order)
    return await chat.post_message(db, conversation, None, body, kind="system", data=data)


def _add_milestones(db, order: Order, items: list[MilestoneInput], proposer: User, start: int = 1,
                    status_: str = "AGREED") -> None:
    now = datetime.now(timezone.utc)
    for offset, item in enumerate(items):
        db.add(OrderMilestone(order_id=order.id, position=start + offset, title=item.title,
                              description=item.description, amount_wei=int(item.amount_wei),
                              delivery_days=item.delivery_days, status=status_, proposed_by_id=proposer.id,
                              created_at=now))


# ------------------------------------------------------------------------------------------------- create
@router.post("", status_code=status.HTTP_201_CREATED, summary="Order a listing (the client)")
async def create_order(body: OrderRequest, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    service = (await db.execute(select(Service).where(Service.id == body.service_id))).scalar_one_or_none()
    if service is None or service.status != "ACTIVE":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Listing not found")
    if service.seller_id == user.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot order your own listing")
    package = next((p for p in service.packages or [] if p.get("tier") == body.package_tier), None)
    if package is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "This listing has no such package")
    seller = await db.get(User, service.seller_id)
    court = courts.court_for_category(service.category_slug)
    order = Order(
        service_id=service.id, package_tier=body.package_tier, client_id=user.id, contractor_id=seller.id,
        initiated_by="client", title=service.title, requirements=body.requirements,
        category_slug=service.category_slug, court_key=court.key, chain_id=config.chain_id(),
        arbitrator_address=court.address, status="REQUESTED", created_at=datetime.now(timezone.utc),
    )
    db.add(order)
    await db.flush()
    items = body.milestones or [MilestoneInput(
        title=f"{package.get('name') or body.package_tier.title()} package",
        description=package.get("description") or "", amount_wei=str(package["price_wei"]),
        delivery_days=int(package["delivery_days"]),
    )]
    _add_milestones(db, order, items, user)
    total = sum(int(i.amount_wei) for i in items)
    order_service.record_event(db, order, user, "requested", {"package": body.package_tier, "total_wei": str(total)})
    live = [
        await _system(db, order, f"{views.display_name(user)} requested this order ({_money(total)}).",
                      {"event": "requested"}),
        await notify.notify(db, seller, type="order_requested", title="New order request",
                            body=f"{views.display_name(user)} wants “{service.title}” for {_money(total)}.",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, user, seller),
    ]
    response = await _respond(db, order, user, "client")
    await notify.publish(live)
    return response


@router.post("/offers", status_code=status.HTTP_201_CREATED, summary="Send a custom offer (the contractor)")
async def create_offer(body: OfferRequest, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    client = await find_user(db, body.client)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    if client.id == user.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot send an offer to yourself")
    service = None
    if body.service_id is not None:
        service = (await db.execute(select(Service).where(Service.id == body.service_id))).scalar_one_or_none()
        if service is None or service.seller_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That is not one of your listings")
    category_slug = service.category_slug if service is not None else body.category_slug
    if category_slug is not None and taxonomy.category(category_slug) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown category")
    court = courts.court_for_category(category_slug)
    order = Order(
        service_id=service.id if service else None, client_id=client.id, contractor_id=user.id,
        initiated_by="contractor", title=body.title, requirements=body.description, category_slug=category_slug,
        court_key=court.key, chain_id=config.chain_id(), arbitrator_address=court.address, status="OFFERED",
        created_at=datetime.now(timezone.utc),
    )
    db.add(order)
    await db.flush()
    _add_milestones(db, order, body.milestones, user)
    total = sum(int(i.amount_wei) for i in body.milestones)
    order_service.record_event(db, order, user, "offered", {"total_wei": str(total)})
    direct = await chat.direct_conversation(db, user, client)
    offer_data = {"order_id": str(order.id), "title": body.title, "total_wei": str(total),
                  "milestones": len(body.milestones)}
    live = [
        await chat.post_message(db, direct, user, body.description, kind="offer", data=offer_data),
        await _system(db, order, f"{views.display_name(user)} sent a custom offer ({_money(total)}).",
                      {"event": "offered"}),
        await notify.notify(db, client, type="offer_received", title="You received a custom offer",
                            body=f"{views.display_name(user)}: “{body.title}” for {_money(total)}.",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, client, user),
    ]
    response = await _respond(db, order, user, "contractor")
    await notify.publish(live)
    return response


# --------------------------------------------------------------------------------------------------- read
@router.get("", summary="The caller's orders (as client and as contractor)")
async def list_orders(
    user: CurrentUser,
    db: DbSession,
    role: Annotated[Literal["any", "client", "contractor"], Query()] = "any",
    state: Annotated[Literal["all", "open", "pending", "active", "completed", "closed"], Query()] = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    if role == "client":
        condition = Order.client_id == user.id
    elif role == "contractor":
        condition = Order.contractor_id == user.id
    else:
        condition = or_(Order.client_id == user.id, Order.contractor_id == user.id)
    statuses = {
        "open": ("REQUESTED", "OFFERED", "ACCEPTED", "ACTIVE"), "pending": ("REQUESTED", "OFFERED", "ACCEPTED"),
        "active": ("ACTIVE",), "completed": ("COMPLETED",), "closed": ("DECLINED", "CANCELLED"),
    }.get(state)
    query = select(Order).where(condition)
    if statuses:
        query = query.where(Order.status.in_(statuses))
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (await db.execute(
        query.options(*order_service.ORDER_LOAD).order_by(Order.created_at.desc(), Order.order_number.desc())
        .limit(limit).offset(offset)
    )).scalars().all()
    from app.db.models import Conversation

    conversations = {c.order_id: c.id for c in (await db.execute(
        select(Conversation).where(Conversation.order_id.in_([o.id for o in rows])))).scalars()} if rows else {}
    unread = await chat.unread_counts(db, user, list(conversations.values()))
    return {"total": total, "limit": limit, "offset": offset,
            "items": [order_service.order_summary(o, user, unread=unread.get(conversations.get(o.id), 0))
                      for o in rows]}


@router.get("/{order_id}", summary="Order page: terms, milestones with escrow state, timeline and reviews")
async def get_order(order_id: UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order = await _load(db, order_id)
    role = order_service.role_of(order, user)
    if role is None:
        if order.agreement_id is None or not await is_juror_for_agreement(db, order.agreement_id, user.id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the order's parties and its jurors can view it")
        return await order_service.order_detail(db, order, user, "juror", await reader.review_period_seconds())
    return await _respond(db, order, user, role)


# ------------------------------------------------------------------------------------------- negotiation
@router.post("/{order_id}/accept", summary="Accept a request (contractor) or an offer (client)")
async def accept_order(order_id: UUID, user: CurrentUser, db: DbSession,
                       pin_json: Annotated[PinJson, Depends(get_meta_pinner)]) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if order.status not in order_service.NEGOTIATING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This order is {order.status} and can no longer be accepted")
    if order_service.initiator_id(order) == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Waiting for the other party to answer")
    order.meta_evidence_cid = await pin_json(order_service.meta_evidence(order, order.client, order.contractor),
                                             name=f"pact-order-{order.order_number}-terms")
    order.status = "ACCEPTED"
    order.accepted_at = datetime.now(timezone.utc)
    order_service.record_event(db, order, user, "accepted")
    client_hint = "Fund the first milestone to start the work."
    live = [
        await _system(db, order, f"{views.display_name(user)} accepted. {client_hint}", {"event": "accepted"}),
        await notify.notify(
            db, _other(order, user), type="order_accepted",
            title="Your offer was accepted" if role == "client" else "Your order was accepted",
            body=(f"{views.display_name(user)} accepted “{order.title}”. "
                  + ("They can now fund the first milestone." if role == "client" else client_hint)),
            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response


async def _close(db, order: Order, user: User, role: str, new_status: str, reason: str) -> dict[str, Any]:
    verb = "declined" if new_status == "DECLINED" else "cancelled"
    order.status = new_status
    order.close_reason = reason.strip() or None
    order.closed_at = datetime.now(timezone.utc)
    order_service.record_event(db, order, user, verb, {"reason": reason.strip()})
    suffix = f": {reason.strip()}" if reason.strip() else "."
    live = [
        await _system(db, order, f"{views.display_name(user)} {verb} this order{suffix}", {"event": verb}),
        await notify.notify(db, _other(order, user), type=f"order_{verb}", title=f"Order {verb}",
                            body=f"{views.display_name(user)} {verb} “{order.title}”{suffix}",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response


@router.post("/{order_id}/decline", summary="Decline a request or an offer you received")
async def decline_order(order_id: UUID, body: Reason, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if order.status not in order_service.NEGOTIATING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This order is {order.status} and can no longer be declined")
    if order_service.initiator_id(order) == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You sent this one: cancel it instead")
    return await _close(db, order, user, role, "DECLINED", body.reason)


@router.post("/{order_id}/cancel", summary="Withdraw your own request/offer, or cancel an order nobody funded yet")
async def cancel_order(order_id: UUID, body: Reason, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if order.status in order_service.NEGOTIATING:
        if order_service.initiator_id(order) != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the sender can withdraw it: decline it instead")
    elif order.status != "ACCEPTED":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Funds are in escrow: the contractor can refund a milestone, or either party can open a dispute")
    return await _close(db, order, user, role, "CANCELLED", body.reason)


# -------------------------------------------------------------------------------------------- milestones
@router.post("/{order_id}/milestones", status_code=status.HTTP_201_CREATED,
             summary="Propose another milestone under this order (either party)")
async def propose_milestone(order_id: UUID, body: MilestoneInput, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if order.status not in ("ACCEPTED", "ACTIVE", "COMPLETED"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Milestones can be added once the order is accepted")
    position = max((m.position for m in order.milestones), default=0) + 1
    if position > order_service.MAX_MILESTONES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"An order can have at most {order_service.MAX_MILESTONES} milestones")
    _add_milestones(db, order, [body], user, start=position, status_="PROPOSED")
    if order.status == "COMPLETED":  # follow-up work reopens the order
        order.status, order.closed_at = "ACTIVE", None
    order_service.record_event(db, order, user, "milestone_proposed",
                               {"position": position, "title": body.title, "amount_wei": body.amount_wei})
    live = [
        await _system(db, order, f"{views.display_name(user)} proposed a milestone: “{body.title}” "
                      f"({_money(body.amount_wei)}, {body.delivery_days} day(s)).",
                      {"event": "milestone_proposed", "position": position}),
        await notify.notify(db, _other(order, user), type="milestone_proposed", title="New milestone proposed",
                            body=f"{views.display_name(user)} proposed “{body.title}” for {_money(body.amount_wei)} "
                                 f"on “{order.title}”.",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id), "position": position}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response


async def _milestone_action(db, order_id: UUID, milestone_id: UUID, user: User, action: str) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    item = next((m for m in order.milestones if m.id == milestone_id), None)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone not found")
    funded = item.position in order_service.onchain_by_position(order)
    if action in ("accept", "decline"):
        if item.status != "PROPOSED":
            raise HTTPException(status.HTTP_409_CONFLICT, f"This milestone is {item.status}")
        if item.proposed_by_id == user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Waiting for the other party to answer your proposal")
        item.status = "AGREED" if action == "accept" else "DECLINED"
        verb = "accepted" if action == "accept" else "declined"
    else:  # withdraw: the proposer takes back a proposal, or either party drops an agreed milestone nobody funded
        if funded or item.status not in ("PROPOSED", "AGREED"):
            raise HTTPException(status.HTTP_409_CONFLICT, "Only an unfunded milestone can be withdrawn")
        if item.status == "PROPOSED" and item.proposed_by_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the proposer can withdraw it: decline it instead")
        if item.position == 1:  # MilestoneEscrow.openOrder funds milestone 1: the order cannot start without it
            raise HTTPException(status.HTTP_409_CONFLICT, "The first milestone cannot be removed: cancel the order instead")
        item.status = "WITHDRAWN"
        verb = "withdrew"
    order_service.record_event(db, order, user, f"milestone_{item.status.lower()}",
                               {"position": item.position, "title": item.title})
    order_service.refresh_status(order, order_service.onchain_by_position(order))
    hint = " The client can fund it now." if item.status == "AGREED" else ""
    live = [
        await _system(db, order, f"{views.display_name(user)} {verb} the milestone “{item.title}”.{hint}",
                      {"event": f"milestone_{item.status.lower()}", "position": item.position}),
        await notify.notify(db, _other(order, user), type=f"milestone_{item.status.lower()}",
                            title=f"Milestone {item.status.lower()}",
                            body=f"{views.display_name(user)} {verb} “{item.title}” on “{order.title}”.{hint}",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id), "position": item.position}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response


@router.post("/{order_id}/milestones/{milestone_id}/accept", summary="Agree to a proposed milestone")
async def accept_milestone(order_id: UUID, milestone_id: UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return await _milestone_action(db, order_id, milestone_id, user, "accept")


@router.post("/{order_id}/milestones/{milestone_id}/decline", summary="Decline a proposed milestone")
async def decline_milestone(order_id: UUID, milestone_id: UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return await _milestone_action(db, order_id, milestone_id, user, "decline")


@router.post("/{order_id}/milestones/{milestone_id}/withdraw", summary="Withdraw a milestone that was not funded")
async def withdraw_milestone(order_id: UUID, milestone_id: UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    return await _milestone_action(db, order_id, milestone_id, user, "withdraw")


@router.post("/{order_id}/revision", summary="Ask the contractor to revise a delivered milestone (the client)")
async def request_revision(order_id: UUID, body: RevisionRequest, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if role != "client":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the client can ask for a revision")
    onchain = order_service.onchain_by_position(order).get(body.milestone_position)
    if onchain is None or onchain.state != "SUBMITTED":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a delivered milestone can be sent back for revision")
    item = next((m for m in order.milestones if m.position == body.milestone_position), None)
    title = item.title if item else f"Milestone {body.milestone_position}"
    order_service.record_event(db, order, user, "revision_requested",
                               {"position": body.milestone_position, "message": body.message})
    conversation = await chat.order_conversation(db, order)
    live = [
        await chat.post_message(db, conversation, user, body.message, data={"event": "revision_requested",
                                                                             "position": body.milestone_position}),
        await _system(db, order, f"{views.display_name(user)} asked for a revision of “{title}”. The contractor "
                      "can deliver again; the review period restarts with the new delivery.",
                      {"event": "revision_requested", "position": body.milestone_position}),
        await notify.notify(db, order.contractor, type="revision_requested", title="Revision requested",
                            body=f"{views.display_name(user)} asked for changes to “{title}”.",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response


# ------------------------------------------------------------------------------------------------ reviews
@router.post("/{order_id}/reviews", status_code=status.HTTP_201_CREATED,
             summary="Review the other party of a completed order (once each)")
async def review_order(order_id: UUID, body: ReviewInput, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    order, role = await _party(db, order_id, user)
    if order.status != "COMPLETED":
        raise HTTPException(status.HTTP_409_CONFLICT, "Reviews open when the order is completed")
    other = _other(order, user)
    db.add(Review(order_id=order.id, service_id=order.service_id, reviewer_id=user.id, reviewee_id=other.id,
                  reviewer_role=role, rating=body.rating, comment=body.comment.strip(),
                  created_at=datetime.now(timezone.utc)))
    if role == "client" and order.service is not None:
        order.service.rating_sum += body.rating
        order.service.rating_count += 1
    order_service.record_event(db, order, user, "reviewed", {"rating": body.rating})
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already reviewed this order") from exc
    live = [
        await notify.notify(db, other, type="review_received", title=f"You received a {body.rating}-star review",
                            body=f"{views.display_name(user)} reviewed “{order.title}”.",
                            link=f"/orders/{order.id}", data={"order_id": str(order.id)}),
        order_service.live_update(order, order.client, order.contractor),
    ]
    response = await _respond(db, order, user, role)
    await notify.publish(live)
    return response
