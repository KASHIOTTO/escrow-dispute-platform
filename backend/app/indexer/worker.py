"""Blockchain indexer worker.
 
Polls an EVM JSON-RPC node (the local Anvil node, or Arbitrum Sepolia / Arbitrum One) with AsyncWeb3 and mirrors
MilestoneEscrow events (agreements, milestones, disputes, rulings) and Arbitrator court events (phases, rounds,
juror draws, commits, reveals, slashing) into PostgreSQL. Every indexed log is also appended to `chain_events`
(the timeline the read APIs serve) and, after the database commit, published to Redis for WebSocket clients.

Milestone state only ever moves FORWARD: INITIALIZED to DEPOSITED to SUBMITTED to DISPUTED to APPROVED/REFUNDED/
RESOLVED. The rule is enforced in SQL (see STATE_RANK), so replaying old blocks can never move a row backwards.
Disputes move forward by (round, phase) for the same reason.

The same transaction also keeps the marketplace in step (app.services.order_sync): it links agreements to the
orders they were opened for, closes finished orders, and writes notifications and order-chat system messages.
 
 Run:  python -m app.indexer.worker
Env:  RPC_URL, ESCROW_CONTRACT_ADDRESS, ARBITRATOR_CONTRACT_ADDRESS (comma-separated court addresses; default: the
      courts in app.marketplace.courts), DATABASE_URL (also stores the block cursor), REDIS_URL (optional: live
      notifications), INDEXER_START_BLOCK, INDEXER_CONFIRMATIONS,
      INDEXER_BLOCK_BATCH_SIZE, INDEXER_POLL_INTERVAL_SECONDS, INDEXER_MAX_BACKOFF_SECONDS
 One worker process indexes one chain; point RPC_URL at Anvil or at an Arbitrum RPC.
 """
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import signal
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import case, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from web3 import AsyncHTTPProvider, AsyncWeb3

from web3._utils.events import get_event_data

from app.chain.abi import (
    ALL_COURT_EVENTS,
    COURT_ABI,
    COURT_EVENTS,
    ESCROW_ABI,
    ESCROW_EVENTS,
    TOPIC_TO_ABI,
    event_signature,
    phase_name,
    topic0,
)


from app.core.cid import bytes32_to_cid_v0
from app.core.config import env_float, env_int, env_list, env_str
from app.core.ids import agreement_uuid, dispute_uuid, milestone_uuid
from app.db.models import (
    Agreement,
    ChainCursor,
    ChainEvent,
    Dispute,
    JurorDraw,
    Milestone,
    User,
    VotingRound,
)
from app.marketplace import courts as court_registry
from app.services import order_sync

logger = logging.getLogger("escrow.indexer")

MILESTONE_SUBMITTED_SIGNATURE = "MilestoneSubmitted(uint256,uint256,bytes32)"
MAX_PG_INT = 2**31 - 1  # milestones.milestone_index is INT
NOTIFICATION_CHANNEL = "escrow:notifications"

# Every escrow event that's mirrored, keyed by name inside MilestoneEscrow.sol
EVENT_SIGNATURES: dict[str, str] = {name: event_signature(entry) for name, entry in ESCROW_EVENTS.items()}

# States that only move to a higher rank, not same or lower ranks.
STATE_RANK: dict[str, int] = {
    "INITIALIZED": 0,
    "DEPOSITED": 1,
    "SUBMITTED": 2,
    "DISPUTED": 3,
    "APPROVED": 4,
    "REFUNDED": 4,
    "RESOLVED": 4,
}

# Court phases in the order they occur within a round (RESOLVED is terminal).
PHASE_RANK: dict[str, int] = {"WAITING": 0, "COMMIT": 1, "REVEAL": 2, "APPEAL": 3, "RESOLVED": 9}

_MAX_SAFE_JSON_INT = 2**53 - 1


@dataclass(frozen=True)
class IndexerSettings:
    rpc_url: str
    contract_address: str
    database_url: str
    redis_url: str = ""
    start_block: int = 0
    confirmations: int = 0
    batch_size: int = 2000
    poll_interval: float = 2.0
    max_backoff: float = 30.0
    court_addresses: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_env(cls) -> "IndexerSettings":
        settings = cls(
            rpc_url=env_str("RPC_URL", "http://localhost:8545"),
            contract_address=env_str("ESCROW_CONTRACT_ADDRESS"),
            database_url=env_str("DATABASE_URL"),
            redis_url=env_str("REDIS_URL"),
            start_block=env_int("INDEXER_START_BLOCK", 0),
            confirmations=env_int("INDEXER_CONFIRMATIONS", 0),
            batch_size=env_int("INDEXER_BLOCK_BATCH_SIZE", 2000),
            poll_interval=env_float("INDEXER_POLL_INTERVAL_SECONDS", 2.0),
            max_backoff=env_float("INDEXER_MAX_BACKOFF_SECONDS", 30.0),
            # Every registered court by default, so a listing's category can pick any of them.
            court_addresses=tuple(env_list("ARBITRATOR_CONTRACT_ADDRESS") or court_registry.court_addresses()),
        )
        missing = [name for name, value in (("ESCROW_CONTRACT_ADDRESS", settings.contract_address),
                                            ("DATABASE_URL", settings.database_url)) if not value]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
        if settings.batch_size < 1:
            raise RuntimeError("INDEXER_BLOCK_BATCH_SIZE must be >= 1")
        return settings


class CursorStore(Protocol):
    async def get(self) -> int | None: ...
    async def set(self, block_number: int) -> None: ...


class MemoryCursorStore:
    def __init__(self) -> None:
        self._value: int | None = None

    async def get(self) -> int | None:
        return self._value

    async def set(self, block_number: int) -> None:
        self._value = block_number


class RedisCursorStore:
    """Persists the last fully indexed block so restarts resume instead of rescanning."""

    def __init__(self, redis_url: str, key: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(redis_url, decode_responses=True)
        self._key = key

    async def get(self) -> int | None:
        value = await self._redis.get(self._key)
        return int(value) if value is not None else None

    async def set(self, block_number: int) -> None:
        await self._redis.set(self._key, block_number)

    async def close(self) -> None:
        await self._redis.aclose()



class DbCursorStore:
    """Keeps the cursor next to the data it describes: wiping the database also rewinds the indexer."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], name: str) -> None:
        self._session_factory = session_factory
        self._name = name[:200]
        self._last: int | None = None

    async def get(self) -> int | None:
        async with self._session_factory() as session:
            value = (await session.execute(
                select(ChainCursor.block_number).where(ChainCursor.name == self._name))).scalar_one_or_none()
        self._last = value
        return value

    async def set(self, block_number: int) -> None:
        if block_number == self._last:
            return
        stmt = insert(ChainCursor).values(name=self._name, block_number=block_number,
                                          updated_at=datetime.now(timezone.utc))
        stmt = stmt.on_conflict_do_update(index_elements=[ChainCursor.name], set_={
            "block_number": stmt.excluded.block_number, "updated_at": stmt.excluded.updated_at})
        async with self._session_factory() as session, session.begin():
            await session.execute(stmt)
        self._last = block_number


class Publisher(Protocol):
    async def publish(self, messages: list[dict[str, Any]]) -> None: ...


class RedisPublisher:
    """Publishes committed events to Redis pub/sub for the API's WebSocket hub (best effort)."""

    def __init__(self, redis_url: str, channel: str = NOTIFICATION_CHANNEL) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(redis_url, decode_responses=True)
        self._channel = channel

    async def publish(self, messages: list[dict[str, Any]]) -> None:
        for message in messages:
            await self._redis.publish(self._channel, json.dumps(message, default=str))

    async def close(self) -> None:
        await self._redis.aclose()


def _deadline_to_datetime(deadline: int) -> datetime:
    try:
        return datetime.fromtimestamp(deadline, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return datetime.max.replace(tzinfo=timezone.utc)


# SQL expression to turn a milestone state value into STATE_RANK
def _state_rank(column):
    return case(*[(column == state, rank) for state, rank in STATE_RANK.items()], else_=-1)


def _json_safe(value: Any) -> Any:
    """Event args -> JSON: bytes as hex, big ints as strings (JavaScript loses precision above 2^53)."""
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= _MAX_SAFE_JSON_INT else str(value)
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value if isinstance(value, (str, float)) or value is None else str(value)


@dataclass
class _Context:
    """What one log touched: used for the chain_events row and the notification."""

    agreement_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    dispute_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    extra_participants: set[str] = field(default_factory=set)
    live: list[dict[str, Any]] = field(default_factory=list)  # notifications / chat pushes caused by this log


class _Deferred(Exception):
    """A court event arrived before the escrow's DisputeRaised (same transaction): retry at the end of the batch."""


class EscrowEventIndexer:
    def __init__(
        self,
        w3: AsyncWeb3,
        contract_address: str,
        session_factory: async_sessionmaker[AsyncSession],
        cursor: CursorStore,
        *,
        start_block: int = 0,
        confirmations: int = 0,
        batch_size: int = 2000,
        court_addresses: tuple[str, ...] | list[str] = (),
        publisher: Publisher | None = None,
    ) -> None:
        self.w3 = w3
        self.address = AsyncWeb3.to_checksum_address(contract_address)
        self.court_addresses = tuple(AsyncWeb3.to_checksum_address(a) for a in court_addresses)
        self.contract = w3.eth.contract(address=self.address, abi=ESCROW_ABI)
        self.court = w3.eth.contract(abi=COURT_ABI)  # decoding only; addresses are matched per log
        self.escrow_topics = {topic0(entry): entry["name"] for entry in ESCROW_EVENTS.values()}
        self.court_topics = {topic0(entry): entry["name"] for entry in ALL_COURT_EVENTS}
        self.topic_to_event = {**self.escrow_topics, **self.court_topics}
        self.topics = list(self.escrow_topics) + (list(self.court_topics) if self.court_addresses else [])     
        self.topic0 = AsyncWeb3.to_hex(AsyncWeb3.keccak(text=MILESTONE_SUBMITTED_SIGNATURE))
        self.session_factory = session_factory
        self.cursor = cursor
        self.start_block = start_block
        self.confirmations = confirmations
        self.batch_size = batch_size
        self.publisher = publisher
        self._chain_id: int | None = None
        self._block_times: dict[int, datetime | None] = {}

    async def chain_id(self) -> int:
        if self._chain_id is None:
            self._chain_id = await self.w3.eth.chain_id
        return self._chain_id

    def _log_addresses(self) -> str | list[str]:
        return [self.address, *self.court_addresses] if self.court_addresses else self.address

    async def poll_once(self) -> int:
        """Index every confirmed block after the cursor. Returns the number of events synced."""
        head = await self.w3.eth.block_number - self.confirmations
        last_indexed = await self.cursor.get()
        if last_indexed is not None and last_indexed > head + self.confirmations:
            logger.error("The chain is at block %s but block %s was already indexed: the node was reset while the "
                         "database was kept. Reset both together (docker compose down -v).", head, last_indexed)
        from_block = self.start_block if last_indexed is None else last_indexed + 1
        synced = 0
        while from_block <= head:
            to_block = min(from_block + self.batch_size - 1, head)
            logs = await self.w3.eth.get_logs(
                {"address": self._log_addresses(), "topics": [self.topics], "fromBlock": from_block, "toBlock": to_block}
            )
            if logs:
                notifications: list[dict[str, Any]] = []
                # One transaction per block range: the cursor only advances after the rows commit.
                async with self.session_factory() as session, session.begin():
                    deferred = []
                    deferred_disputes: set[tuple[str, int]] = set()
                    for log in sorted(logs, key=lambda item: (item["blockNumber"], item["logIndex"])):
                        try:
                            synced += await self._index_log(session, log, notifications, deferred_disputes=deferred_disputes)
                        except _Deferred:
                            deferred.append(log)
                    for log in deferred:
                        synced += await self._index_log(session, log, notifications, final=True)
                await self._publish(notifications)
            await self.cursor.set(to_block)
            from_block = to_block + 1
        self._block_times.clear()
        return synced

    async def _publish(self, notifications: list[dict[str, Any]]) -> None:
        if self.publisher is None or not notifications:
            return
        try:
            await self.publisher.publish(notifications)
        except Exception:  # notifications are best effort; the database is the source of truth
            logger.exception("Could not publish %d notification(s)", len(notifications))

    async def _block_time(self, block_number: int) -> datetime | None:
        if block_number not in self._block_times:
            try:
                block = await self.w3.eth.get_block(block_number)
                self._block_times[block_number] = datetime.fromtimestamp(int(block["timestamp"]), tz=timezone.utc)
            except Exception:
                logger.warning("Could not read the timestamp of block %s", block_number)
                self._block_times[block_number] = None
        return self._block_times[block_number]  

    async def sync_log(self, session: AsyncSession, log: Any) -> int:
        """Apply one log to the database. Returns 1 if the event was handled, 0 if skipped."""
        return await self._index_log(session, log, [], final=True)

    async def _index_log(self, session: AsyncSession, log: Any, notifications: list[dict[str, Any]], *, final: bool = False, deferred_disputes: set[tuple[str, int]] | None = None) -> int:
        topic = AsyncWeb3.to_hex(log["topics"][0]).lower()
        source = AsyncWeb3.to_checksum_address(log["address"])
        if source == self.address and topic in self.escrow_topics:
            abi_entry = TOPIC_TO_ABI[topic]
            name = abi_entry["name"]
            args = get_event_data(self.w3.codec, abi_entry, log)["args"]
            block_time = await self._block_time(int(log["blockNumber"]))
            ctx = await self._apply_escrow_event(session, name, args, log=log, block_time=block_time)
        elif source in self.court_addresses and topic in self.court_topics:
            abi_entry = TOPIC_TO_ABI[topic]
            name = abi_entry["name"]
            args = get_event_data(self.w3.codec, abi_entry, log)["args"]
            block_time = await self._block_time(int(log["blockNumber"]))
            ctx = await self._apply_court_event(
                session, source, name, args, final=final, block_time=block_time, deferred_disputes=deferred_disputes,
                key=f"{AsyncWeb3.to_hex(log['transactionHash'])}:{int(log['logIndex'])}",
            )
        else:
            return 0
        if ctx is None:
            return 0

        chain_id = await self.chain_id()
        tx_hash = AsyncWeb3.to_hex(log["transactionHash"])
        payload = {key: _json_safe(value) for key, value in dict(args).items()}
        await session.execute(
            insert(ChainEvent).values(
                chain_id=chain_id, contract_address=source, event_name=name, block_number=int(log["blockNumber"]),
                block_timestamp=block_time, tx_hash=tx_hash, log_index=int(log["logIndex"]),
                agreement_id=ctx.agreement_id, milestone_id=ctx.milestone_id, dispute_id=ctx.dispute_id,
                payload=payload,
            ).on_conflict_do_nothing(constraint="unique_chain_log")
        )
        notifications.append({
            "type": "chain_event", "event": name, "chain_id": chain_id, "contract_address": source,
            "block_number": int(log["blockNumber"]), "block_timestamp": block_time.isoformat() if block_time else None,
            "tx_hash": tx_hash, "log_index": int(log["logIndex"]),
            "agreement_id": str(ctx.agreement_id) if ctx.agreement_id else None,
            "milestone_id": str(ctx.milestone_id) if ctx.milestone_id else None,
            "dispute_id": str(ctx.dispute_id) if ctx.dispute_id else None,
            "order_id": str(ctx.order_id) if ctx.order_id else None,
            "data": payload,
            "participants": sorted(await self._participants(session, ctx)),
        })
        notifications.extend(ctx.live)
        logger.info("Synced %s block=%s tx=%s", name, log["blockNumber"], tx_hash)
        return 1

    async def _participants(self, session: AsyncSession, ctx: _Context) -> set[str]:
        addresses = set(ctx.extra_participants)
        agreement_id = ctx.agreement_id
        if agreement_id is None and ctx.dispute_id is not None:
            agreement_id = (await session.execute(
                select(Milestone.agreement_id).join(Dispute, Dispute.milestone_id == Milestone.id)
                .where(Dispute.id == ctx.dispute_id)
            )).scalar_one_or_none()
        if agreement_id is not None:
            agreement = await session.get(Agreement, agreement_id)
            if agreement is not None:
                for user_id in (agreement.client_id, agreement.contractor_id):
                    user = await session.get(User, user_id)
                    if user is not None:
                        addresses.add(user.wallet_address)
        if ctx.dispute_id is not None:
            jurors = await session.execute(
                select(User.wallet_address).join(JurorDraw, JurorDraw.juror_id == User.id)
                .where(JurorDraw.dispute_id == ctx.dispute_id)
            )
            addresses.update(jurors.scalars())
        return addresses

    # ------------------------------------------------------------------------------------------- escrow events
    async def _apply_escrow_event(self, session: AsyncSession, name: str, args: Any, *, log: Any = None,
                                  block_time: datetime | None = None) -> _Context | None:
        chain_id = await self.chain_id()
        tx_hash = AsyncWeb3.to_hex(log["transactionHash"]) if log is not None else "0x"
        key = f"{tx_hash}:{int(log['logIndex'])}" if log is not None else uuid.uuid4().hex
        if name == "Evidence":  # ERC-1497: the group id packs (agreement << 128) | milestone
            group = int(args["_evidenceGroupID"])
            agreement_onchain_id, milestone_index = group >> 128, group & (2**128 - 1)
            if not agreement_onchain_id or milestone_index > MAX_PG_INT:
                return None
            agreement_pk = await self._ensure_agreement(session, chain_id, agreement_onchain_id)
            milestone_pk = milestone_uuid(chain_id, self.address, agreement_onchain_id, milestone_index)
            await order_sync.on_evidence(session, milestone_pk, args["_party"], str(args["_evidence"]), tx_hash)
            dispute_pk = (await session.execute(
                select(Dispute.id).where(Dispute.milestone_id == milestone_pk))).scalar_one_or_none()
            if dispute_pk is None:
                return None
            return _Context(agreement_id=agreement_pk, milestone_id=milestone_pk, dispute_id=dispute_pk)

        agreement_onchain_id = int(args["agreementId"])

        if name == "AgreementCreated":
            agreement_pk = await self._ensure_agreement(
                session, chain_id, agreement_onchain_id, client=args["client"], contractor=args["contractor"],
                arbitrator=args["arbitrator"],
            )
            return _Context(agreement_id=agreement_pk)

        if name == "AgreementReference":
            agreement_pk = await self._ensure_agreement(session, chain_id, agreement_onchain_id)
            ctx = _Context(agreement_id=agreement_pk)
            ctx.live, ctx.order_id = await order_sync.on_escrow_event(
                session, name, args, agreement_id=agreement_pk, milestone_id=None, dispute_id=None, key=key,
                block_time=block_time)
            return ctx

        milestone_index = int(args["milestoneId"])
        if milestone_index > MAX_PG_INT:
            logger.warning("Skipping milestone %s of agreement %s: index exceeds INT range",
                           milestone_index, agreement_onchain_id)
            return None
        # Pick the new state and whatever data this event carries
        cid: str | None = None
        amount: int | None = None
        deadline: int | None = None
        if name == "MilestoneFunded":
            new_state, amount, deadline = "DEPOSITED", int(args["amount"]), int(args["deadline"])
        elif name == "MilestoneDeadlineExtended":
            new_state, deadline = "DEPOSITED", int(args["deadline"])
        elif name == "MilestoneSubmitted":
            new_state, cid = "SUBMITTED", bytes32_to_cid_v0(bytes(args["ipfsHash"]))
        elif name == "MilestoneApproved":
            new_state, amount = "APPROVED", int(args["amount"])
        elif name == "MilestoneRefunded":
            new_state, amount = "REFUNDED", int(args["amount"])
        elif name == "DisputeRaised":
            new_state = "DISPUTED"
        else:  # RulingExecuted
            new_state = "RESOLVED"
        agreement_pk = await self._ensure_agreement(session, chain_id, agreement_onchain_id)
        milestone_pk = await self._apply_milestone_event(
            session, chain_id, agreement_pk, agreement_onchain_id, milestone_index,
            new_state=new_state, cid=cid, amount=amount, deadline=deadline,
            # A revised delivery (SUBMITTED again) and a deadline extension (still DEPOSITED) update in place.
            same_state_ok=name in ("MilestoneSubmitted", "MilestoneDeadlineExtended"),
            submitted_at=(block_time or datetime.now(timezone.utc)) if name == "MilestoneSubmitted" else None)
        ctx = _Context(agreement_id=agreement_pk, milestone_id=milestone_pk)

        if name == "DisputeRaised":
            ctx.dispute_id = await self._create_dispute(
                session, chain_id, agreement_pk, agreement_onchain_id, milestone_pk, int(args["disputeId"]),
                raised_by=await self._tx_sender(log))
        elif name == "RulingExecuted":
            dispute = (await session.execute(
                select(Dispute).where(Dispute.milestone_id == milestone_pk))).scalar_one_or_none()
            if dispute is not None:
                dispute.state = "RESOLVED"
                dispute.winning_ruling = int(args["ruling"])
                dispute.phase_deadline = None
                ctx.dispute_id = dispute.id
        await session.flush()
        ctx.live, ctx.order_id = await order_sync.on_escrow_event(
            session, name, args, agreement_id=agreement_pk, milestone_id=milestone_pk, dispute_id=ctx.dispute_id,
            key=key, block_time=block_time)
        return ctx

    async def _tx_sender(self, log: Any) -> str | None:
        """Who sent the transaction (the party that opened a dispute). None when the node cannot say."""
        if log is None:
            return None
        try:
            tx = await self.w3.eth.get_transaction(log["transactionHash"])
            return AsyncWeb3.to_checksum_address(tx["from"])
        except Exception:
            return None

    async def _ensure_agreement(
        self,
        session: AsyncSession,
        chain_id: int,
        agreement_onchain_id: int,
        *,
        client: str | None = None,
        contractor: str | None = None,
        arbitrator: str | None = None,
    ) -> uuid.UUID:
        """Return the agreements.id for this onchain agreement, creating the row if needed. """
        if client is None or contractor is None:
            existing = (await session.execute(
                select(Agreement.id).where(
                    Agreement.chain_id == chain_id,
                    Agreement.onchain_agreement_id == agreement_onchain_id,
                )
            )).scalar_one_or_none()
            if existing is not None:
                return existing
            client, contractor, arbitrator, *_ = await self.contract.functions.agreements(agreement_onchain_id).call()

        client_id = await self._upsert_user(session, client)
        contractor_id = await self._upsert_user(session, contractor)
        arbitrator_address = AsyncWeb3.to_checksum_address(arbitrator) if arbitrator else None
        stmt = insert(Agreement).values(
            id=agreement_uuid(chain_id, self.address, agreement_onchain_id),
            chain_id=chain_id,
            onchain_agreement_id=agreement_onchain_id,
            client_id=client_id,
            contractor_id=contractor_id,
            arbitrator_address=arbitrator_address,
            title=f"Agreement #{agreement_onchain_id}",
            terms_ipfs_hash="",  # Terms are off-chain metadata; the contract does not carry them.
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[Agreement.chain_id, Agreement.onchain_agreement_id],
            # Fill in the arbitrator if an earlier fallback row lacked it; never overwrite API-owned fields.
            set_={"arbitrator_address": case(
                (Agreement.arbitrator_address.is_(None), stmt.excluded.arbitrator_address),
                else_=Agreement.arbitrator_address)},           
        ).returning(Agreement.id)
        return (await session.execute(stmt)).scalar_one()

    async def _apply_milestone_event(
        self,
        session: AsyncSession,
        chain_id: int,
        agreement_pk: uuid.UUID,
        agreement_onchain_id: int,
        milestone_index: int,
        *,
        new_state: str,
        cid: str | None,
        amount: int | None,
        deadline: int | None,
        same_state_ok: bool = False,
        submitted_at: datetime | None = None,
    ) -> uuid.UUID:
        new_rank = STATE_RANK[new_state]
        # Forward only; `same_state_ok` additionally lets an event refresh a row that is already in its state.
        can_apply = (or_(_state_rank(Milestone.state) < new_rank, Milestone.state == new_state)
                     if same_state_ok else _state_rank(Milestone.state) < new_rank)
        existing_id = (await session.execute(
            select(Milestone.id).where(
                Milestone.agreement_id == agreement_pk,
                Milestone.milestone_index == milestone_index,
            )
        )).scalar_one_or_none()

        changes: dict[str, Any] = {"state": new_state}
        if cid is not None:
            changes["submission_ipfs_hash"] = cid
        if amount is not None:
            changes["amount_wei"] = amount
        if deadline is not None:
            changes["deadline"] = _deadline_to_datetime(deadline)
        if submitted_at is not None:
            changes["submitted_at"] = submitted_at

        if existing_id is not None:
            await session.execute(
                update(Milestone)
                .where(Milestone.id == existing_id, can_apply)
                .values(**changes)
            )
            return existing_id

        # No row yet (worker started mid-chain): fill amount/deadline from the contract if the event
        # did not carry them, because both columns are NOT NULL.
        if amount is None or deadline is None:
            chain_amount, chain_deadline, _state, chain_hash, _dispute = await self.contract.functions.getMilestone(
                agreement_onchain_id, milestone_index
            ).call()
            changes.setdefault("amount_wei", int(chain_amount))
            changes.setdefault("deadline", _deadline_to_datetime(int(chain_deadline)))
            if "submission_ipfs_hash" not in changes and any(bytes(chain_hash)):
                # We missed the MilestoneSubmitted log, but the contract still holds the digest.
                changes["submission_ipfs_hash"] = bytes32_to_cid_v0(bytes(chain_hash))
            
        milestone_pk = milestone_uuid(chain_id, self.address, agreement_onchain_id, milestone_index)
        stmt = insert(Milestone).values(
            id=milestone_pk,
            agreement_id=agreement_pk,
            milestone_index=milestone_index,
            title=f"Milestone #{milestone_index}",
            **changes,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="unique_agreement_milestone",
            set_=changes,
            where=can_apply,
        )
        await session.execute(stmt)
        return milestone_pk

    async def _create_dispute(self, session: AsyncSession, chain_id: int, agreement_pk: uuid.UUID,
                              agreement_onchain_id: int, milestone_pk: uuid.UUID, onchain_dispute_id: int,
                              raised_by: str | None = None) -> uuid.UUID:
        agreement = await session.get(Agreement, agreement_pk)
        arbitrator = agreement.arbitrator_address if agreement is not None else None
        _client, _contractor, chain_arbitrator, extra_data, *_ = await self.contract.functions.agreements(
            agreement_onchain_id).call()
        arbitrator = arbitrator or AsyncWeb3.to_checksum_address(chain_arbitrator)
        # Kleros-style arbitratorExtraData: the first 32-byte word selects the subcourt (0 = general court).
        extra = bytes(extra_data)
        subcourt = int.from_bytes(extra[:32], "big") if len(extra) >= 32 else 0
        dispute_pk = dispute_uuid(chain_id, arbitrator, onchain_dispute_id)
        await session.execute(
            insert(Dispute).values(
                id=dispute_pk, milestone_id=milestone_pk, chain_id=chain_id, arbitrator_address=arbitrator,
                arbitrator_dispute_id=onchain_dispute_id, subcourt_id=subcourt if subcourt <= MAX_PG_INT else 0,
                current_round=0, state="WAITING",
                raised_by_id=await self._upsert_user(session, raised_by) if raised_by else None,
            ).on_conflict_do_nothing()
        )
        return dispute_pk

    # -------------------------------------------------------------------------------------------- court events
    async def _apply_court_event(self, session: AsyncSession, court: str, name: str, args: Any, *, 
    final: bool, block_time: datetime | None, deferred_disputes: set[tuple[str, int]] | None = None,
    key: str | None = None) -> _Context | None:
        chain_id = await self.chain_id()
        onchain_dispute_id = int(args.get("disputeID", args.get("disputeId", 0)))
        dispute_key = (court, onchain_dispute_id)

        # Defer any subsequent event if an earlier event for this dispute was already deferred
        if not final and deferred_disputes is not None and dispute_key in deferred_disputes:
            raise _Deferred()

        dispute = (await session.execute(
            select(Dispute).where(Dispute.chain_id == chain_id, Dispute.arbitrator_address == court,
                                  Dispute.arbitrator_dispute_id == onchain_dispute_id)
        )).scalar_one_or_none()

        if dispute is None:
            if not final:
                if deferred_disputes is not None:
                    deferred_disputes.add(dispute_key)
                raise _Deferred()
            logger.info("Ignoring %s for dispute %s of %s: not raised through the indexed escrow",
                        name, onchain_dispute_id, court)
            return None

        ctx = _Context(dispute_id=dispute.id)
        if "roundIndex" in args:
            round_index = int(args["roundIndex"])
        elif "round" in args:
            round_index = int(args["round"])
        else:
            round_index = dispute.current_round

        block_time = block_time or datetime.now(timezone.utc)

        if name == "PhaseChanged":
            phase = phase_name(int(args["phase"]))
            deadline = int(args["deadline"])
            current = (dispute.current_round, PHASE_RANK.get(dispute.state, -1))
            incoming = (round_index, PHASE_RANK.get(phase, -1))
            if dispute.state != "RESOLVED" and (dispute.state == "WAITING" or phase == "RESOLVED" or incoming >= current):
                dispute.state = phase
                dispute.current_round = max(dispute.current_round, round_index)
                dispute.phase_deadline = _deadline_to_datetime(deadline) if phase != "RESOLVED" and deadline else None
            if phase == "APPEAL" and deadline:
                await session.execute(update(VotingRound).where(
                    VotingRound.dispute_id == dispute.id, VotingRound.round_index == round_index,
                ).values(appeal_deadline=_deadline_to_datetime(deadline)))

        elif name == "RoundStarted":
            values = dict(drawn_juror_count=int(args["jurorCount"]),
                          commit_deadline=_deadline_to_datetime(int(args["commitDeadline"])),
                          reveal_deadline=_deadline_to_datetime(int(args["revealDeadline"])))
            await session.execute(insert(VotingRound).values(
                dispute_id=dispute.id, round_index=round_index, **values,
            ).on_conflict_do_update(constraint="unique_dispute_round", set_=values))
            if round_index > 0:
                await session.execute(update(VotingRound).where(
                    VotingRound.dispute_id == dispute.id, VotingRound.round_index < round_index,
                ).values(appealed=True))

        elif name == "JurorsDrawn":
            drawn_jurors = [AsyncWeb3.to_checksum_address(j) for j in args["drawnJurors"]]
            commit_deadline = _deadline_to_datetime(int(args["commitDeadline"]))
            reveal_deadline = _deadline_to_datetime(int(args["revealDeadline"]))

            round_values = dict(
                drawn_juror_count=len(drawn_jurors),
                commit_deadline=commit_deadline,
                reveal_deadline=reveal_deadline,
            )
            await session.execute(
                insert(VotingRound).values(
                    dispute_id=dispute.id, round_index=round_index, **round_values
                ).on_conflict_do_update(constraint="unique_dispute_round", set_=round_values)
            )

            juror_counts: dict[str, int] = {}
            for juror_addr in drawn_jurors:
                juror_counts[juror_addr] = juror_counts.get(juror_addr, 0) + 1
                ctx.extra_participants.add(juror_addr)

            for juror_addr, votes in juror_counts.items():
                juror_id = await self._upsert_user(session, juror_addr)
                await session.execute(
                    insert(JurorDraw).values(
                        dispute_id=dispute.id, round_index=round_index, juror_id=juror_id, drawn_votes=votes
                    ).on_conflict_do_update(
                        constraint="unique_round_juror", set_={"drawn_votes": votes}
                    )
                )

            dispute.current_round = max(dispute.current_round, round_index)
            dispute.state = "COMMIT"
            dispute.phase_deadline = commit_deadline
            appeal_deadline = await self._appeal_deadline(court, onchain_dispute_id, round_index)
            if appeal_deadline is not None:
                await session.execute(update(VotingRound).where(
                    VotingRound.dispute_id == dispute.id, VotingRound.round_index == round_index,
                ).values(appeal_deadline=appeal_deadline))

        elif name in ("VoteCommitted", "VoteRevealed", "JurorDrawn", "JurorSlashed"):
            juror = AsyncWeb3.to_checksum_address(args["juror"])
            juror_id = await self._upsert_user(session, juror)
            ctx.extra_participants.add(juror)

            if name == "JurorDrawn":
                await session.execute(insert(JurorDraw).values(
                    dispute_id=dispute.id, round_index=round_index, juror_id=juror_id, drawn_votes=int(args["votes"]),
                ).on_conflict_do_update(constraint="unique_round_juror", set_={"drawn_votes": int(args["votes"])}))
            elif name == "VoteCommitted":
                await session.execute(
                    update(JurorDraw)
                    .where(
                        JurorDraw.dispute_id == dispute.id,
                        JurorDraw.round_index == round_index,
                        JurorDraw.juror_id == juror_id,
                    )
                    .values(
                        committed_at=case(
                            (JurorDraw.committed_at.is_(None), block_time),
                            else_=JurorDraw.committed_at,
                        )
                    )
                )
            elif name == "VoteRevealed":
                choice = int(args.get("ruling", args.get("choice", 0)))
                await session.execute(
                    update(JurorDraw)
                    .where(
                        JurorDraw.dispute_id == dispute.id,
                        JurorDraw.round_index == round_index,
                        JurorDraw.juror_id == juror_id,
                    )
                    .values(
                        committed_at=case(
                            (JurorDraw.committed_at.is_(None), block_time),
                            else_=JurorDraw.committed_at,
                        ),
                        revealed_at=case(
                            (JurorDraw.revealed_at.is_(None), block_time),
                            else_=JurorDraw.revealed_at,
                        ),
                        vote_choice=choice,
                    )
                )
            elif name == "JurorSlashed":
                await session.execute(
                    update(JurorDraw)
                    .where(
                        JurorDraw.dispute_id == dispute.id,
                        JurorDraw.round_index == round_index,
                        JurorDraw.juror_id == juror_id,
                    )
                    .values(slashed_amount=int(args["amount"]))
                )

        elif name == "DisputeAppealed":
            new_round_index = int(args["newRoundIndex"])
            dispute.current_round = new_round_index
            dispute.state = "APPEAL"

            if new_round_index > 0:
                await session.execute(
                    update(VotingRound)
                    .where(VotingRound.dispute_id == dispute.id, VotingRound.round_index == new_round_index - 1)
                    .values(appealed=True)
                )

        elif name == "RulingFinalized":
            dispute.state = "RESOLVED"
            dispute.winning_ruling = int(args["winningRuling"])
            dispute.phase_deadline = None

        await session.flush()
        ctx.live = await order_sync.on_court_event(session, name, args, dispute=dispute, round_index=round_index,
                                                   key=key or uuid.uuid4().hex)
        return ctx

    async def _appeal_deadline(self, court: str, onchain_dispute_id: int, round_index: int) -> datetime | None:
        """When the round's appeal window closes (known up front on JurorCourt; None on courts without getRound)."""
        try:
            round_data = await self.w3.eth.contract(address=court, abi=COURT_ABI).functions.getRound(
                onchain_dispute_id, round_index).call()
            return _deadline_to_datetime(int(round_data[4])) if int(round_data[4]) else None
        except Exception:
            return None

    @staticmethod
    async def _upsert_user(session: AsyncSession, wallet_address: str):
        stmt = insert(User).values(wallet_address=AsyncWeb3.to_checksum_address(wallet_address))
        stmt = stmt.on_conflict_do_update(
            index_elements=[User.wallet_address],
            set_={"wallet_address": stmt.excluded.wallet_address},
        ).returning(User.id)
        return (await session.execute(stmt)).scalar_one()

def cursor_key(chain_id: int, settings: IndexerSettings) -> str:
    base = f"indexer:{chain_id}:{settings.contract_address.lower()}:escrow_events"
    if settings.court_addresses:  # watching a new court must rescan from the start block, not resume
        digest = hashlib.sha256(",".join(sorted(a.lower() for a in settings.court_addresses)).encode()).hexdigest()
        base += f":courts-{digest[:12]}"
    return f"{base}:last_block"


async def run(settings: IndexerSettings, stop_event: asyncio.Event | None = None) -> None:
    from app.db.session import get_engine, get_session_factory

    stop_event = stop_event or asyncio.Event()
    w3 = AsyncWeb3(AsyncHTTPProvider(settings.rpc_url, request_kwargs={"timeout": 30}))
    session_factory = get_session_factory(settings.database_url)
    cursor: CursorStore = MemoryCursorStore()
    publisher = RedisPublisher(settings.redis_url) if settings.redis_url else None
    indexer: EscrowEventIndexer | None = None
    failures = 0

    logger.info("Indexer starting: rpc=%s contract=%s courts=%s", settings.rpc_url, settings.contract_address, ",".join(settings.court_addresses) or "-")
    try:
        while not stop_event.is_set():
            delay = settings.poll_interval
            try:
                if indexer is None:
                    chain_id = await w3.eth.chain_id  # fails fast (and retries) until the node is reachable
                    cursor = DbCursorStore(session_factory, cursor_key(chain_id, settings))
                    indexer = EscrowEventIndexer(
                        w3, settings.contract_address, session_factory, cursor,
                        start_block=settings.start_block,
                        confirmations=settings.confirmations,
                        batch_size=settings.batch_size,
                        court_addresses=settings.court_addresses,
                        publisher=publisher,
                    )
                    logger.info("Connected to chain %s; resuming after block %s", chain_id, await cursor.get())
                synced = await indexer.poll_once()
                if synced:
                    logger.info("Indexed %s event(s)", synced)
                failures = 0
            except Exception:  # keep polling through RPC/DB outages with exponential backoff
                failures += 1
                delay = min(settings.poll_interval * 2**failures, settings.max_backoff)
                logger.exception("Indexer iteration failed (attempt %s); retrying in %.1fs", failures, delay)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
    finally:
        if publisher is not None:
            await publisher.close()
        await get_engine(settings.database_url).dispose()
        logger.info("Indexer stopped")


def main() -> None:
    logging.basicConfig(level=env_str("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = IndexerSettings.from_env()

    async def _main() -> None:
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:  # e.g. Windows
                pass
        await run(settings, stop_event)

    asyncio.run(_main())


if __name__ == "__main__":
    main()
