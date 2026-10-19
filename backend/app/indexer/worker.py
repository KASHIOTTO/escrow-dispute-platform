"""Blockchain indexer worker.

Polls an EVM JSON-RPC node (the local Anvil node, or Arbitrum Sepolia / Arbitrum One) for
MilestoneEscrow `MilestoneSubmitted` events with AsyncWeb3 and mirrors them into PostgreSQL.

Milestone state only ever moves FORWARD: INITIALIZED to DEPOSITED to SUBMITTED to APPROVED/REFUNDED
The rule is enforced in SQL (see STATE_RANK), so replaying old blocks can never move a row backwards.

Run:  python -m app.indexer.worker
Env:  RPC_URL, ESCROW_CONTRACT_ADDRESS, DATABASE_URL, REDIS_URL (optional cursor store),
      INDEXER_START_BLOCK, INDEXER_CONFIRMATIONS, INDEXER_BLOCK_BATCH_SIZE,
      INDEXER_POLL_INTERVAL_SECONDS, INDEXER_MAX_BACKOFF_SECONDS
One worker process indexes one chain; point RPC_URL at Anvil or at an Arbitrum RPC.
"""
from __future__ import annotations

import asyncio
import logging
import signal
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol
import uuid

from sqlalchemy import case, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from web3 import AsyncHTTPProvider, AsyncWeb3

from app.core.cid import bytes32_to_cid_v0
from app.core.config import env_float, env_int, env_str
from app.core.ids import agreement_uuid, milestone_uuid
from app.db.models import Agreement, Milestone, User

logger = logging.getLogger("escrow.indexer")

MILESTONE_SUBMITTED_SIGNATURE = "MilestoneSubmitted(uint256,uint256,bytes32)"
MAX_PG_INT = 2**31 - 1  # milestones.milestone_index is INT

#Every event that's mirrored, keyed by name inside MilestoneEscrow.sol
EVENT_SIGNATURES: dict[str, str] = {
    "AgreementCreated": "AgreementCreated(uint256,address,address,address)",
    "MilestoneFunded": "MilestoneFunded(uint256,uint256,uint256,uint256)",
    "MilestoneSubmitted": MILESTONE_SUBMITTED_SIGNATURE,
    "MilestoneApproved": "MilestoneApproved(uint256,uint256,uint256)",
    "MilestoneRefunded": "MilestoneRefunded(uint256,uint256,uint256)",
}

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

# Minimal ABI: the event we index plus the views used to hydrate rows.
ESCROW_ABI: list[dict[str, Any]] = [
    {
        "type": "event",
        "name": "MilestoneSubmitted",
        "anonymous": False,
        "inputs": [
            {"name": "agreementId", "type": "uint256", "indexed": True},
            {"name": "milestoneId", "type": "uint256", "indexed": True},
            {"name": "ipfsHash", "type": "bytes32", "indexed": False},
        ],
    },
    {
        "type": "function",
        "name": "agreements",
        "stateMutability": "view",
        "inputs": [{"name": "", "type": "uint256"}],
        "outputs": [
            {"name": "client", "type": "address"},
            {"name": "contractor", "type": "address"},
            {"name": "arbitrator", "type": "address"},
            {"name": "arbitratorExtraData", "type": "bytes"},
            {"name": "milestoneCount", "type": "uint256"},
        ],
    },
    {
        "type": "function",
        "name": "getMilestone",
        "stateMutability": "view",
        "inputs": [
            {"name": "_agreementId", "type": "uint256"},
            {"name": "_milestoneId", "type": "uint256"},
        ],
        "outputs": [
            {"name": "amount", "type": "uint256"},
            {"name": "deadline", "type": "uint256"},
            {"name": "state", "type": "uint8"},
            {"name": "submissionIpfsHash", "type": "bytes32"},
            {"name": "disputeId", "type": "uint256"},
        ],
    },
    # New ABI entries
    {
        "type": "event",
        "name": "AgreementCreated",
        "anonymous": False,
        "inputs": [
            {"name": "agreementId", "type": "uint256", "indexed": True},
            {"name": "client", "type": "address", "indexed": True},
            {"name": "contractor", "type": "address", "indexed": True},
            {"name": "arbitrator", "type": "address", "indexed": False},
        ],
    },
    {
        "type": "event",
        "name": "MilestoneFunded",
        "anonymous": False,
        "inputs": [
            {"name": "agreementId", "type": "uint256", "indexed": True},
            {"name": "milestoneId", "type": "uint256", "indexed": True},
            {"name": "amount", "type": "uint256", "indexed": False},
            {"name": "deadline", "type": "uint256", "indexed": False},
        ],
    },
    {
        "type": "event",
        "name": "MilestoneApproved",
        "anonymous": False,
        "inputs": [
            {"name": "agreementId", "type": "uint256", "indexed": True},
            {"name": "milestoneId", "type": "uint256", "indexed": True},
            {"name": "amount", "type": "uint256", "indexed": False},
        ],
    },
    {
        "type": "event",
        "name": "MilestoneRefunded",
        "anonymous": False,
        "inputs": [
            {"name": "agreementId", "type": "uint256", "indexed": True},
            {"name": "milestoneId", "type": "uint256", "indexed": True},
            {"name": "amount", "type": "uint256", "indexed": False},
        ],
    },
]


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


def _deadline_to_datetime(deadline: int) -> datetime:
    try:
        return datetime.fromtimestamp(deadline, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return datetime.max.replace(tzinfo=timezone.utc)

# SQL expression to turn a milestone state value into STATE_RANK
def _state_rank(column):
    return case(*[(column == state, rank) for state, rank in STATE_RANK.items()], else_=-1)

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
    ) -> None:
        self.w3 = w3
        self.address = AsyncWeb3.to_checksum_address(contract_address)
        self.contract = w3.eth.contract(address=self.address, abi=ESCROW_ABI)
        self.event = self.contract.events.MilestoneSubmitted()
        self.topic_to_event = {AsyncWeb3.to_hex(AsyncWeb3.keccak(text=signature)).lower(): name for name, signature in EVENT_SIGNATURES.items()}
        self.topics = list(self.topic_to_event)
        self.topic0 = AsyncWeb3.to_hex(AsyncWeb3.keccak(text=MILESTONE_SUBMITTED_SIGNATURE))
        self.session_factory = session_factory
        self.cursor = cursor
        self.start_block = start_block
        self.confirmations = confirmations
        self.batch_size = batch_size
        self._chain_id: int | None = None

    async def chain_id(self) -> int:
        if self._chain_id is None:
            self._chain_id = await self.w3.eth.chain_id
        return self._chain_id

    async def poll_once(self) -> int:
        """Index every confirmed block after the cursor. Returns the number of events synced."""
        head = await self.w3.eth.block_number - self.confirmations
        last_indexed = await self.cursor.get()
        from_block = self.start_block if last_indexed is None else last_indexed + 1
        synced = 0
        while from_block <= head:
            to_block = min(from_block + self.batch_size - 1, head)
            logs = await self.w3.eth.get_logs(
                {"address": self.address, "topics": [self.topics], "fromBlock": from_block, "toBlock": to_block}
            )
            if logs:
                # One transaction per block range: the cursor only advances after the rows commit.
                async with self.session_factory() as session, session.begin():
                    for log in sorted(logs, key=lambda item: (item["blockNumber"], item["logIndex"])):
                        synced += await self.sync_log(session, log)
            await self.cursor.set(to_block)
            from_block = to_block + 1
        return synced

    async def sync_log(self, session: AsyncSession, log: Any) -> int:
        """Apply one log to the database. Returns 1 if the event was handled, 0 if skipped."""
        name = self.topic_to_event.get(AsyncWeb3.to_hex(log["topics"][0]).lower())
        if name is None:
            return 0
        args = getattr(self.contract.events, name)().process_log(log)["args"]
        chain_id = await self.chain_id()
        agreement_onchain_id = int(args["agreementId"])

        if name == "AgreementCreated":
            await self._ensure_agreement(
                session, chain_id, agreement_onchain_id, client=args["client"], contractor=args["contractor"]
            )
        else:
            milestone_index = int(args["milestoneId"])
            if milestone_index > MAX_PG_INT:
                logger.warning("Skipping milestone %s of agreement %s: index exceeds INT range",
                               milestone_index, agreement_onchain_id)
                return 0
            # Pick the new state and whatever data this event carries
            cid: str | None = None
            amount: int | None = None
            deadline: int | None = None
            if name == "MilestoneFunded":
                new_state, amount, deadline = "DEPOSITED", int(args["amount"]), int(args["deadline"])
            elif name == "MilestoneSubmitted":
                new_state, cid = "SUBMITTED", bytes32_to_cid_v0(bytes(args["ipfsHash"]))
            elif name == "MilestoneApproved":
                new_state, amount = "APPROVED", int(args["amount"])
            else: 
                new_state, amount = "REFUNDED", int(args["amount"])
            agreement_pk = await self._ensure_agreement(session, chain_id, agreement_onchain_id)
            await self._apply_milestone_event(
                session, chain_id, agreement_pk, agreement_onchain_id, milestone_index,
                new_state=new_state, cid=cid, amount=amount, deadline=deadline,)

        logger.info("Synced %s agreement=%s block=%s tx=%s", name, agreement_onchain_id, log["blockNumber"], AsyncWeb3.to_hex(log["transactionHash"]))
        return 1

    async def _ensure_agreement(
        self,
        session: AsyncSession,
        chain_id: int,
        agreement_onchain_id: int,
        *,
        client: str | None = None,
        contractor: str | None = None,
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
            client, contractor, *_ = await self.contract.functions.agreements(agreement_onchain_id).call()

        client_id = await self._upsert_user(session, client)
        contractor_id = await self._upsert_user(session, contractor)
        stmt = insert(Agreement).values(
            id=agreement_uuid(chain_id, self.address, agreement_onchain_id),
            chain_id=chain_id,
            onchain_agreement_id=agreement_onchain_id,
            client_id=client_id,
            contractor_id=contractor_id,
            title=f"Agreement #{agreement_onchain_id}",
            terms_ipfs_hash="",  # Terms are off-chain metadata; the contract does not carry them.
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[Agreement.chain_id, Agreement.onchain_agreement_id],
            set_={"onchain_agreement_id": stmt.excluded.onchain_agreement_id},  # no-op so RETURNING yields the id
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
    ) -> None:
        new_rank = STATE_RANK[new_state]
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

        if existing_id is not None:
            await session.execute(
                update(Milestone)
                .where(Milestone.id == existing_id, _state_rank(Milestone.state) < new_rank)
                .values(**changes)
            )
            return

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

        stmt = insert(Milestone).values(
            id=milestone_uuid(chain_id, self.address, agreement_onchain_id, milestone_index),
            agreement_id=agreement_pk,
            milestone_index=milestone_index,
            title=f"Milestone #{milestone_index}",
            **changes,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="unique_agreement_milestone",
            set_=changes,
            where=_state_rank(Milestone.state) < new_rank,
        )
        await session.execute(stmt)

    @staticmethod
    async def _upsert_user(session: AsyncSession, wallet_address: str):
        stmt = insert(User).values(wallet_address=AsyncWeb3.to_checksum_address(wallet_address))
        stmt = stmt.on_conflict_do_update(
            index_elements=[User.wallet_address],
            set_={"wallet_address": stmt.excluded.wallet_address},
        ).returning(User.id)
        return (await session.execute(stmt)).scalar_one()


async def run(settings: IndexerSettings, stop_event: asyncio.Event | None = None) -> None:
    from app.db.session import get_engine, get_session_factory

    stop_event = stop_event or asyncio.Event()
    w3 = AsyncWeb3(AsyncHTTPProvider(settings.rpc_url, request_kwargs={"timeout": 30}))
    session_factory = get_session_factory(settings.database_url)
    cursor: CursorStore = MemoryCursorStore()
    indexer: EscrowEventIndexer | None = None
    failures = 0

    logger.info("Indexer starting: rpc=%s contract=%s", settings.rpc_url, settings.contract_address)
    try:
        while not stop_event.is_set():
            delay = settings.poll_interval
            try:
                if indexer is None:
                    chain_id = await w3.eth.chain_id  # fails fast (and retries) until the node is reachable
                    if settings.redis_url:
                        cursor = RedisCursorStore(
                            settings.redis_url,
                            f"indexer:{chain_id}:{settings.contract_address.lower()}:escrow_events:last_block",
                        )
                    indexer = EscrowEventIndexer(
                        w3, settings.contract_address, session_factory, cursor,
                        start_block=settings.start_block,
                        confirmations=settings.confirmations,
                        batch_size=settings.batch_size,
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
        if isinstance(cursor, RedisCursorStore):
            await cursor.close()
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
