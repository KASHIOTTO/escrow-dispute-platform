import uuid
from datetime import datetime, timezone

import pytest
from eth_abi import decode, encode
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from web3 import AsyncWeb3
from web3.providers.async_base import AsyncBaseProvider

from app.core.cid import b58decode, b58encode, bytes32_to_cid_v0, cid_v0_to_bytes32
from app.core.ids import agreement_uuid, milestone_uuid
from app.db.models import Agreement, Milestone, User
from app.indexer.worker import (
    MILESTONE_SUBMITTED_SIGNATURE,
    IndexerSettings,
    MemoryCursorStore,
    MilestoneSubmittedIndexer,
    _deadline_to_datetime,
)
from tests.conftest import SAMPLE_CID, apply_schema_sql, requires_db

ESCROW = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
CLIENT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
CONTRACTOR = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
DEADLINE = 1_800_000_000
TOPIC0 = AsyncWeb3.to_hex(AsyncWeb3.keccak(text=MILESTONE_SUBMITTED_SIGNATURE))


# ---------------------------------------------------------------- pure helpers
def test_base58_matches_reference_vector():
    assert b58encode(b"Hello World!") == "2NEpo7TZRRrLZSi2U"
    assert b58decode("2NEpo7TZRRrLZSi2U") == b"Hello World!"
    assert b58encode(b"\x00\x00\x01") == "112"
    assert b58decode("112") == b"\x00\x00\x01"


def test_cid_v0_round_trips_through_bytes32():
    digest = cid_v0_to_bytes32(SAMPLE_CID)
    assert len(digest) == 32
    assert bytes32_to_cid_v0(digest) == SAMPLE_CID


@pytest.mark.parametrize("bad", ["bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi", "Qm123", "0OIl"])
def test_cid_v0_rejects_non_v0_input(bad):
    with pytest.raises(ValueError):
        cid_v0_to_bytes32(bad)


def test_onchain_ids_map_to_stable_uuid5():
    # Same vectors are asserted against frontend/src/lib/ids.ts so both sides derive identical ids.
    assert agreement_uuid(31337, ESCROW, 1) == uuid.UUID("dc91eb19-b861-5984-ad2a-4c21121f066c")
    assert milestone_uuid(31337, ESCROW, 1, 1) == uuid.UUID("dc1dd7a5-6df5-5e56-a6d4-ee1050871239")
    assert agreement_uuid(31337, ESCROW.lower(), 1) == agreement_uuid(31337, ESCROW, 1)
    assert agreement_uuid(421614, ESCROW, 1) != agreement_uuid(31337, ESCROW, 1)


def test_deadline_conversion_clamps_out_of_range_values():
    assert _deadline_to_datetime(DEADLINE) == datetime.fromtimestamp(DEADLINE, tz=timezone.utc)
    assert _deadline_to_datetime(2**255).year == 9999


def test_settings_require_contract_and_database(monkeypatch):
    monkeypatch.delenv("ESCROW_CONTRACT_ADDRESS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="ESCROW_CONTRACT_ADDRESS, DATABASE_URL"):
        IndexerSettings.from_env()

    monkeypatch.setenv("ESCROW_CONTRACT_ADDRESS", ESCROW)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db/escrow")
    monkeypatch.setenv("RPC_URL", "https://sepolia-rollup.arbitrum.io/rpc")
    monkeypatch.setenv("INDEXER_CONFIRMATIONS", "3")
    settings = IndexerSettings.from_env()
    assert settings.rpc_url.startswith("https://sepolia-rollup.arbitrum.io")
    assert settings.confirmations == 3


# ---------------------------------------------------------------- fake JSON-RPC node
class FakeChain(AsyncBaseProvider):
    """Minimal JSON-RPC node: serves eth_getLogs / eth_call so the real web3 decoding path runs."""

    def __init__(self, chain_id: int = 31337) -> None:
        super().__init__()
        self.chain_id = chain_id
        self.head = 0
        self.logs: list[dict] = []
        self.agreements: dict[int, tuple] = {}
        self.milestones: dict[tuple[int, int], tuple] = {}
        self.get_logs_ranges: list[tuple[int, int]] = []
        self.failing_agreements: set[int] = set()

    def submit(self, block: int, agreement_id: int, milestone_id: int, digest: bytes, amount: int = 10**18) -> None:
        self.agreements[agreement_id] = (CLIENT, CONTRACTOR, "0x" + "00" * 19 + "03", b"", milestone_id)
        self.milestones[(agreement_id, milestone_id)] = (amount, DEADLINE, 2, digest, 0)
        self.logs.append({
            "address": ESCROW,
            "topics": [TOPIC0, "0x" + agreement_id.to_bytes(32, "big").hex(), "0x" + milestone_id.to_bytes(32, "big").hex()],
            "data": "0x" + digest.hex(),
            "blockNumber": hex(block),
            "blockHash": "0x" + f"{block:064x}",
            "transactionHash": "0x" + f"{block * 100 + len(self.logs):064x}",
            "transactionIndex": "0x0",
            "logIndex": hex(len(self.logs)),
            "removed": False,
        })
        self.head = max(self.head, block)

    async def is_connected(self, show_traceback: bool = False) -> bool:
        return True

    async def make_request(self, method, params):
        if method == "eth_chainId":
            result = hex(self.chain_id)
        elif method == "eth_blockNumber":
            result = hex(self.head)
        elif method == "eth_getLogs":
            flt = params[0]
            low, high = int(flt["fromBlock"], 16), int(flt["toBlock"], 16)
            addresses = flt["address"] if isinstance(flt["address"], list) else [flt["address"]]
            self.get_logs_ranges.append((low, high))
            result = [log for log in self.logs
                      if low <= int(log["blockNumber"], 16) <= high
                      and log["address"].lower() in {a.lower() for a in addresses}
                      and log["topics"][0] == flt["topics"][0]]
        elif method == "eth_call":
            call = params[0]
            data = bytes.fromhex((call.get("data") or call.get("input"))[2:])
            sel, args = data[:4], data[4:]
            if sel == AsyncWeb3.keccak(text="agreements(uint256)")[:4]:
                (agreement_id,) = decode(["uint256"], args)
                if agreement_id in self.failing_agreements:
                    return {"jsonrpc": "2.0", "id": 0, "error": {"code": -32000, "message": "execution reverted"}}
                out = encode(["address", "address", "address", "bytes", "uint256"], self.agreements[agreement_id])
            elif sel == AsyncWeb3.keccak(text="getMilestone(uint256,uint256)")[:4]:
                key = decode(["uint256", "uint256"], args)
                out = encode(["uint256", "uint256", "uint8", "bytes32", "uint256"], self.milestones[tuple(key)])
            else:
                raise AssertionError(f"unexpected eth_call selector {sel.hex()}")
            result = "0x" + out.hex()
        else:
            raise AssertionError(f"unexpected RPC method {method}")
        return {"jsonrpc": "2.0", "id": 0, "result": result}


@pytest.fixture
async def indexer_env(pg_schema):
    engine, _ = pg_schema
    await apply_schema_sql(engine)  # index into the real production DDL
    chain = FakeChain()
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    def build(**kwargs):
        return MilestoneSubmittedIndexer(AsyncWeb3(chain), ESCROW, sessions, kwargs.pop("cursor", MemoryCursorStore()),
                                         **kwargs)

    return chain, sessions, build


async def _count(sessions, model):
    async with sessions() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


@requires_db
async def test_indexer_syncs_milestone_submitted_into_postgres(indexer_env):
    chain, sessions, build = indexer_env
    digest = cid_v0_to_bytes32(SAMPLE_CID)
    chain.submit(block=3, agreement_id=1, milestone_id=1, digest=digest, amount=2 * 10**18)
    cursor = MemoryCursorStore()
    indexer = build(cursor=cursor)

    assert await indexer.poll_once() == 1
    assert await cursor.get() == 3

    async with sessions() as session:
        milestone = (await session.execute(select(Milestone))).scalar_one()
        agreement = (await session.execute(select(Agreement))).scalar_one()
        wallets = set((await session.execute(select(User.wallet_address))).scalars())

    assert wallets == {CLIENT, CONTRACTOR}
    assert agreement.onchain_agreement_id == 1
    assert agreement.id == agreement_uuid(31337, ESCROW, 1)
    assert agreement.status == "CREATED"
    assert milestone.id == milestone_uuid(31337, ESCROW, 1, 1)
    assert milestone.agreement_id == agreement.id
    assert milestone.state == "SUBMITTED"
    assert milestone.submission_ipfs_hash == SAMPLE_CID
    assert milestone.amount_wei == 2 * 10**18
    assert milestone.deadline == datetime.fromtimestamp(DEADLINE, tz=timezone.utc)

    # Nothing new on-chain: nothing re-synced and the node is not re-scanned.
    chain.get_logs_ranges.clear()
    assert await indexer.poll_once() == 0
    assert chain.get_logs_ranges == []


@requires_db
async def test_indexer_is_idempotent_when_blocks_are_replayed(indexer_env):
    chain, sessions, build = indexer_env
    chain.submit(block=1, agreement_id=7, milestone_id=2, digest=b"\x11" * 32)
    await build().poll_once()
    await build().poll_once()  # fresh in-memory cursor => replays from start_block

    assert await _count(sessions, Milestone) == 1
    assert await _count(sessions, Agreement) == 1
    assert await _count(sessions, User) == 2


@requires_db
async def test_indexer_reuses_existing_agreement_rows(indexer_env):
    chain, sessions, build = indexer_env
    existing_id = uuid.uuid4()
    async with sessions() as session, session.begin():
        client = User(wallet_address=CLIENT)
        contractor = User(wallet_address=CONTRACTOR)
        session.add_all([client, contractor])
        await session.flush()
        session.add(Agreement(id=existing_id, chain_id=31337, onchain_agreement_id=5, client_id=client.id,
                              contractor_id=contractor.id, title="Website rebuild", terms_ipfs_hash=SAMPLE_CID))
    chain.submit(block=2, agreement_id=5, milestone_id=1, digest=b"\x22" * 32)

    await build().poll_once()

    async with sessions() as session:
        milestone = (await session.execute(select(Milestone))).scalar_one()
        agreement = (await session.execute(select(Agreement))).scalar_one()
    assert milestone.agreement_id == existing_id
    assert agreement.title == "Website rebuild"  # API-owned fields are not overwritten


@requires_db
async def test_indexer_batches_block_ranges_and_respects_confirmations(indexer_env):
    chain, sessions, build = indexer_env
    chain.submit(block=2, agreement_id=1, milestone_id=1, digest=b"\x01" * 32)
    chain.submit(block=5, agreement_id=1, milestone_id=2, digest=b"\x02" * 32)
    cursor = MemoryCursorStore()

    synced = await build(cursor=cursor, batch_size=2, confirmations=1).poll_once()

    assert chain.get_logs_ranges == [(0, 1), (2, 3), (4, 4)]  # head 5 - 1 confirmation
    assert synced == 1 and await cursor.get() == 4
    assert await _count(sessions, Milestone) == 1


@requires_db
async def test_indexer_does_not_advance_cursor_when_sync_fails(indexer_env):
    chain, sessions, build = indexer_env
    chain.submit(block=4, agreement_id=1, milestone_id=1, digest=b"\x03" * 32)
    chain.submit(block=4, agreement_id=2, milestone_id=1, digest=b"\x04" * 32)
    chain.failing_agreements = {2}  # second event in the same range fails after the first was written
    cursor = MemoryCursorStore()

    with pytest.raises(Exception):
        await build(cursor=cursor).poll_once()

    assert await cursor.get() is None
    assert await _count(sessions, Milestone) == 0  # whole range rolled back, no partial rows
    assert await _count(sessions, User) == 0

    chain.failing_agreements = set()
    assert await build(cursor=cursor).poll_once() == 2
    assert await cursor.get() == 4


@requires_db
async def test_same_onchain_id_is_allowed_on_different_chains(indexer_env):
    _, sessions, _ = indexer_env
    async with sessions() as session, session.begin():
        client = User(wallet_address=CLIENT)
        contractor = User(wallet_address=CONTRACTOR)
        session.add_all([client, contractor])
        await session.flush()
        common = dict(onchain_agreement_id=1, client_id=client.id, contractor_id=contractor.id,
                      title="t", terms_ipfs_hash=SAMPLE_CID)
        session.add_all([Agreement(chain_id=31337, **common),
                         Agreement(chain_id=421614, **common)])  # same on-chain id, other chain: allowed

    assert await _count(sessions, Agreement) == 2

    async with sessions() as session:
        session.add(Agreement(chain_id=31337, **common))  # same (chain, id) pair again: rejected
        with pytest.raises(Exception, match="unique_chain_agreement"):
            await session.commit()