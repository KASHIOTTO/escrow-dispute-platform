"""Indexer hooks: keep orders, chats and notifications in step with what happened on-chain.

Called by app.indexer.worker inside the indexing transaction. Every function returns the live messages to push
after the commit. Replaying a block is harmless: notifications and system messages are keyed by (tx, log index).
"""
from __future__ import annotations
import math
import uuid
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.api.views import display_name
from app.db.models import (
    Agreement, Dispute, DisputeEvidence, JurorDraw, Milestone, Order, OrderMilestone, Service, User,
)
from app.marketplace import courts
from app.services import chat, notify
from app.services.orders import RULINGS, TERMINAL_STATES, order_id_from_ref, record_event

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


def eth(wei: int | str) -> str:
    return f"{int(wei) / 10**18:.4f}".rstrip("0").rstrip(".") + " ETH"


def when(moment: datetime | None) -> str:
    return moment.astimezone(timezone.utc).strftime("%b %d, %H:%M UTC") if moment else "the deadline"


async def _order_for(session: AsyncSession, agreement_id: uuid.UUID) -> Order | None:
    return (await session.execute(
        select(Order).where(Order.agreement_id == agreement_id)
        .options(selectinload(Order.milestones), selectinload(Order.client), selectinload(Order.contractor))
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()


async def link_order(session: AsyncSession, agreement_id: uuid.UUID, order_ref: bytes,
                     block_time: datetime | None) -> Order | None:
    """AgreementReference: attach the on-chain agreement to the accepted order it was opened for.

    Anyone can emit any reference, so the link is only made when the chain agrees with the order: same client,
    same contractor, same court, and the order is still waiting for its first funding."""
    order_id = order_id_from_ref(order_ref)
    agreement = await session.get(Agreement, agreement_id)
    if order_id is None or agreement is None:
        return None
    order = await session.get(Order, order_id)
    if (order is None or order.agreement_id is not None or order.status != "ACCEPTED"
            or order.chain_id != agreement.chain_id or order.client_id != agreement.client_id
            or order.contractor_id != agreement.contractor_id
            or (agreement.arbitrator_address or "").lower() != order.arbitrator_address.lower()):
        return None
    order.agreement_id = agreement.id
    order.status = "ACTIVE"
    order.started_at = block_time or datetime.now(timezone.utc)
    agreement.title = order.title[:255]
    agreement.terms_ipfs_hash = (order.meta_evidence_cid or "")[:68]
    await session.flush()
    return order


async def ensure_order(session: AsyncSession, agreement_id: uuid.UUID, block_time: datetime | None) -> Order | None:
    """The order behind an agreement. Agreements opened straight on the contract get a shell order, so they show
    up on the parties' pages like any other."""
    order = await _order_for(session, agreement_id)
    if order is not None:
        return order
    agreement = await session.get(Agreement, agreement_id)
    if agreement is None:
        return None
    court = courts.court_by_address(agreement.arbitrator_address)
    now = block_time or datetime.now(timezone.utc)
    session.add(Order(
        id=uuid.uuid5(chat.MESSAGE_NAMESPACE, f"order-for-agreement:{agreement.id}"),
        client_id=agreement.client_id, contractor_id=agreement.contractor_id, initiated_by="client",
        title=agreement.title, requirements="", court_key=court.key if court else None,
        chain_id=agreement.chain_id, arbitrator_address=agreement.arbitrator_address or ZERO_ADDRESS,
        status="ACTIVE", agreement_id=agreement.id, created_at=now, accepted_at=now, started_at=now,
    ))
    await session.flush()
    return await _order_for(session, agreement_id)


async def _milestone_item(session: AsyncSession, order: Order, milestone: Milestone,
                          block_time: datetime | None) -> OrderMilestone:
    item = next((m for m in order.milestones if m.position == milestone.milestone_index), None)
    if item is None:
        now = block_time or datetime.now(timezone.utc)
        days = max(1, math.ceil((milestone.deadline - now).total_seconds() / 86400)) if milestone.deadline else 1
        item = OrderMilestone(id=uuid.uuid4(), order_id=order.id, position=milestone.milestone_index,
                              title=milestone.title, description="", amount_wei=int(milestone.amount_wei),
                              delivery_days=min(days, 365), status="AGREED", proposed_by_id=order.client_id,
                              created_at=now)
        session.add(item)
        order.milestones.append(item)
        await session.flush()
    return item


def _refresh(order: Order, onchain: list[Milestone]) -> str | None:
    """Same rule as orders.refresh_status, on rows the indexer already has in hand."""
    if order.status != "ACTIVE" or not onchain or any(m.state not in TERMINAL_STATES for m in onchain):
        return None
    funded = {m.milestone_index for m in onchain}
    if any(i.status in ("PROPOSED", "AGREED") and i.position not in funded for i in order.milestones):
        return None
    now = datetime.now(timezone.utc)
    order.closed_at = now
    if any(m.state in ("APPROVED", "RESOLVED") for m in onchain):
        order.status, order.completed_at = "COMPLETED", order.completed_at or now
    else:
        order.status, order.close_reason = "CANCELLED", "Every funded milestone was refunded"
    return order.status


async def on_escrow_event(session: AsyncSession, name: str, args: Any, *, agreement_id: uuid.UUID,
                          milestone_id: uuid.UUID | None, dispute_id: uuid.UUID | None, key: str,
                          block_time: datetime | None) -> tuple[list[dict[str, Any]], uuid.UUID | None]:
    """Returns (live messages, order id)."""
    if name == "AgreementCreated":
        return [], None
    if name == "AgreementReference":
        order = await link_order(session, agreement_id, bytes(args["orderRef"]), block_time)
        return [], order.id if order else None
    if milestone_id is None:
        return [], None
    milestone = (await session.execute(
        select(Milestone).where(Milestone.id == milestone_id).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    order = await ensure_order(session, agreement_id, block_time)
    if milestone is None or order is None:
        return [], None
    item = await _milestone_item(session, order, milestone, block_time)
    client, contractor = order.client, order.contractor
    link = f"/orders/{order.id}"
    data = {"order_id": str(order.id), "position": item.position}
    amount = eth(milestone.amount_wei)
    live: list[dict[str, Any] | None] = []

    async def tell(user: User, type: str, title: str, body: str, link_: str = link) -> None:
        live.append(await notify.notify(session, user, type=type, title=title, body=body, link=link_, data=data,
                                        dedupe_key=f"{key}:{type}"))

    system: str | None = None
    if name == "MilestoneFunded":
        if item.status != "AGREED":
            item.status = "AGREED"  # funding it is the client's agreement
        if milestone.title != item.title:
            milestone.title = item.title[:255]
        system = f"Milestone “{item.title}” is funded: {amount} is in escrow. Due {when(milestone.deadline)}."
        await tell(contractor, "milestone_funded", "Milestone funded: you can start",
                   f"{display_name(client)} put {amount} in escrow for “{item.title}”. "
                   f"Deliver by {when(milestone.deadline)}.")
    elif name == "MilestoneDeadlineExtended":
        system = f"The deadline of “{item.title}” was extended to {when(milestone.deadline)}."
        await tell(contractor, "deadline_extended", "Deadline extended",
                   f"“{item.title}” is now due {when(milestone.deadline)}.")
    elif name == "MilestoneSubmitted":
        system = f"“{item.title}” was delivered. The client can approve it, ask for a revision or open a dispute."
        await tell(client, "milestone_delivered", "Delivery received",
                   f"{display_name(contractor)} delivered “{item.title}”. Review it: if you do nothing, {amount} "
                   "is released automatically when the review period ends.")
    elif name == "MilestoneApproved":
        system = f"“{item.title}” was approved: {amount} was released to the contractor."
        await tell(contractor, "milestone_approved", "Payment released",
                   f"{amount} for “{item.title}” was released to your wallet.")
        await tell(client, "milestone_approved", "Milestone completed",
                   f"“{item.title}” is complete and {amount} was released to {display_name(contractor)}.")
    elif name == "MilestoneRefunded":
        system = f"“{item.title}” was refunded: {amount} went back to the client."
        await tell(client, "milestone_refunded", "Milestone refunded",
                   f"{amount} for “{item.title}” was returned to your wallet.")
        await tell(contractor, "milestone_refunded", "Milestone refunded",
                   f"“{item.title}” was cancelled and {amount} went back to {display_name(client)}.")
    elif name == "DisputeRaised":
        dispute = await session.get(Dispute, dispute_id) if dispute_id else None
        court = courts.court_by_address(dispute.arbitrator_address) if dispute else None
        court_name = court.name if court else "the court"
        opener = (await session.get(User, dispute.raised_by_id)) if dispute and dispute.raised_by_id else None
        who = display_name(opener) if opener else "A party"
        dispute_link = f"/disputes/{dispute_id}" if dispute_id else link
        system = f"{who} opened a dispute over “{item.title}”. {court_name} will decide who gets {amount}."
        for user in (client, contractor):
            if opener is not None and user.id == opener.id:
                continue
            await tell(user, "dispute_opened", "A dispute was opened",
                       f"{who} disputes “{item.title}”. Submit your evidence: {court_name} is drawing a jury.",
                       dispute_link)
    elif name == "RulingExecuted":
        ruling = int(args["ruling"])
        outcome = RULINGS.get(ruling, f"Ruling {ruling}")
        dispute_link = f"/disputes/{dispute_id}" if dispute_id else link
        system = f"The jury ruled on “{item.title}”: {outcome.lower()}. {amount} was paid out accordingly."
        for user in (client, contractor):
            await tell(user, "dispute_resolved", "Dispute resolved",
                       f"Final ruling on “{item.title}”: {outcome.lower()}.", dispute_link)

    if system is not None:
        conversation = await chat.order_conversation(session, order)
        live.append(await chat.post_message(session, conversation, None, system, kind="system", dedupe_key=key,
                                            data={"event": name, "position": item.position},
                                            created_at=block_time))

    onchain = list((await session.execute(
        select(Milestone).where(Milestone.agreement_id == agreement_id).execution_options(populate_existing=True)
    )).scalars())
    new_status = _refresh(order, onchain)
    if new_status == "COMPLETED":
        record_event(session, order, None, "completed")
        if order.service_id is not None:
            await session.execute(update(Service).where(Service.id == order.service_id)
                                  .values(orders_completed=Service.orders_completed + 1))
        for user in (client, contractor):
            live.append(await notify.notify(
                session, user, type="order_completed", title="Order completed",
                body=f"“{order.title}” is complete. Leave a review for the other party.", link=link, data=data,
                dedupe_key=f"{key}:order_completed"))
    elif new_status == "CANCELLED":
        record_event(session, order, None, "cancelled", {"reason": order.close_reason})
    live.append({"type": "order_update", "order_id": str(order.id), "status": order.status,
                 "participants": [client.wallet_address, contractor.wallet_address]})
    return [m for m in live if m], order.id


async def on_evidence(session: AsyncSession, milestone_id: uuid.UUID, party: str, uri: str, tx_hash: str) -> None:
    """ERC-1497 Evidence: mark the uploaded evidence whose JSON this URI points at as anchored on-chain."""
    cid = uri.rsplit("/", 1)[-1].strip()
    dispute = (await session.execute(select(Dispute).where(Dispute.milestone_id == milestone_id))).scalar_one_or_none()
    if dispute is None or not cid:
        return
    await session.execute(
        update(DisputeEvidence)
        .where(DisputeEvidence.dispute_id == dispute.id, DisputeEvidence.evidence_json_cid == cid,
               DisputeEvidence.anchored_tx_hash.is_(None))
        .values(anchored_tx_hash=tx_hash))


async def on_court_event(session: AsyncSession, name: str, args: Any, *, dispute: Dispute, round_index: int,
                         key: str) -> list[dict[str, Any]]:
    milestone = await session.get(Milestone, dispute.milestone_id)
    agreement = await session.get(Agreement, milestone.agreement_id) if milestone else None
    if agreement is None:
        return []
    parties = [u for u in (await session.get(User, agreement.client_id),
                           await session.get(User, agreement.contractor_id)) if u is not None]
    link = f"/disputes/{dispute.id}"
    data = {"dispute_id": str(dispute.id), "round": round_index}
    live: list[dict[str, Any] | None] = []

    async def jurors(round_only: bool = True) -> list[User]:
        query = select(User).join(JurorDraw, JurorDraw.juror_id == User.id).where(JurorDraw.dispute_id == dispute.id)
        if round_only:
            query = query.where(JurorDraw.round_index == round_index)
        return list((await session.execute(query.distinct())).scalars())

    async def tell(users: list[User], type: str, title: str, body: str) -> None:
        live.extend(await notify.notify_many(session, users, type=type, title=title, body=body, link=link, data=data,
                                             dedupe_key=f"{key}:{type}"))

    if name == "JurorsDrawn":
        commit_deadline = datetime.fromtimestamp(int(args["commitDeadline"]), tz=timezone.utc)
        await tell(await jurors(), "juror_drawn", "You were drawn as a juror",
                   f"Read the case and commit your vote before {when(commit_deadline)}. "
                   "Jurors who do not vote lose part of their stake.")
        label = "A jury was drawn" if round_index == 0 else f"Appeal round {round_index}: a larger jury was drawn"
        await tell(parties, "jury_drawn", label, f"Jurors vote until {when(commit_deadline)}. You can still add evidence.")
    elif name == "PhaseChanged":
        from app.chain.abi import phase_name

        phase = phase_name(int(args["phase"]))
        deadline = datetime.fromtimestamp(int(args["deadline"]), tz=timezone.utc) if int(args["deadline"]) else None
        if phase == "REVEAL":
            await tell(await jurors(), "juror_reveal", "Reveal your vote",
                       f"Voting is closed. Reveal your vote before {when(deadline)} or lose part of your stake.")
        elif phase == "APPEAL":
            await tell(parties, "appeal_window", "The jury has voted",
                       f"The result is in. Either party can appeal until {when(deadline)}; otherwise it becomes final.")
    elif name == "DisputeAppealed":
        await tell(parties, "dispute_appealed", "The ruling was appealed",
                   "A larger jury will be drawn and the case is heard again.")
    elif name == "JurorSlashed":
        juror = (await session.execute(select(User).where(User.wallet_address == args["juror"]))).scalar_one_or_none()
        if juror is not None:
            amount = f"{int(args['amount']) / 10**18:g} JURY"
            await tell([juror], "juror_slashed", "Part of your stake was slashed",
                       f"You lost {amount} for not revealing a vote, or for voting against the final ruling.")
    elif name == "RulingFinalized":
        await tell(await jurors(round_only=False), "juror_resolved", "A case you judged is closed",
                   "The final ruling was executed. Any juror fees you earned can be withdrawn from the jury page.")
    return [m for m in live if m]
