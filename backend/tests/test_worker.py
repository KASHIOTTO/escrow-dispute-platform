import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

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
    EscrowEventIndexer,
    _deadline_to_datetime,
)
from tests.conftest import SAMPLE_CID, apply_schema_sql, requires_db

ESCROW = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
CLIENT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
CONTRACTOR = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
DEADLINE = 1_800_000_000
AMOUNT = 10**18
DIGEST = bytes(range(32))
BLOCK_TIME_0 = 1_700_000_000 # FakeChain block n has timestamp BLOCK_TIME_0 + 12 * n 
CID = bytes32_to_cid_v0(DIGEST)

TOPIC0 = AsyncWeb3.to_hex(AsyncWeb3.keccak(text=MILESTONE_SUBMITTED_SIGNATURE))
TOPIC_AGREEMENT_CREATED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="AgreementCreated(uint256,address,address,address)"))
TOPIC_MILESTONE_FUNDED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="MilestoneFunded(uint256,uint256,uint256,uint256)"))
TOPIC_MILESTONE_APPROVED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="MilestoneApproved(uint256,uint256,uint256)"))
TOPIC_MILESTONE_REFUNDED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="MilestoneRefunded(uint256,uint256,uint256)"))

#Dispute testing for worker
COURT = "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512"
JUROR = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
TOPIC_DISPUTE_RAISED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="DisputeRaised(uint256,uint256,uint256)"))
TOPIC_JURORS_DRAWN = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="JurorsDrawn(uint256,uint256,address[],uint256,uint256)"))
TOPIC_VOTE_COMMITTED = AsyncWeb3.to_hex(AsyncWeb3.keccak(text="VoteCommitted(uint256,uint256,address,bytes32)"))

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
        self.rpc_calls: list[str] = []        
        self._next_agreement_id = 1

    def submit(self, agreement_id: int = 1, milestone_id: int = 1, digest: bytes = DIGEST, block: int | None = None, amount: int | None = None ) -> None:
        blk = self._next_block(block)
        if agreement_id not in self.agreements:
            self.agreements[agreement_id] = (CLIENT, CONTRACTOR, "0x" + "00" * 20, b"", milestone_id)
        existing = self.milestones.get((agreement_id, milestone_id))
        if amount is None:
            amount = existing[0] if existing else AMOUNT
        dl = existing[1] if existing else DEADLINE
        self.milestones[(agreement_id, milestone_id)] = (amount, dl, 2, digest, 0)

        self._append_log(blk, TOPIC0, [
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            "0x" + milestone_id.to_bytes(32, "big").hex(),
        ], digest)
        
    def _next_block(self, block: int | None = None) -> int:
        if block is not None:
            self.head = max(self.head, block)
            return block
        self.head += 1
        return self.head

    def create_agreement(self, client: str = CLIENT, contractor: str = CONTRACTOR, arbitrator: str = "0x" + "00" * 20, block: int | None = None) -> int:
        agreement_id = self._next_agreement_id
        self._next_agreement_id += 1
        blk = self._next_block(block)
        self.agreements[agreement_id] = (client, contractor, arbitrator, b"", 0)
        
        client_topic = "0x000000000000000000000000" + client[2:].lower()
        contractor_topic = "0x000000000000000000000000" + contractor[2:].lower()
        data = encode(["address"], [AsyncWeb3.to_checksum_address(arbitrator)])
        
        self._append_log(blk, TOPIC_AGREEMENT_CREATED, [
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            client_topic,
            contractor_topic,
        ], data)
        return agreement_id

    def fund(self, agreement_id: int, milestone_id: int, amount: int = AMOUNT, deadline: int = DEADLINE, block: int | None = None) -> None:
        blk = self._next_block(block)
        existing = self.milestones.get((agreement_id, milestone_id))
        sub_hash = existing[3] if existing else b"\x00" * 32
        self.milestones[(agreement_id, milestone_id)] = (amount, deadline, 1, sub_hash, 0)
        
        data = encode(["uint256", "uint256"], [amount, deadline])
        self._append_log(blk, TOPIC_MILESTONE_FUNDED, [
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            "0x" + milestone_id.to_bytes(32, "big").hex(),
        ], data)

    def approve(self, agreement_id: int, milestone_id: int, amount: int | None = None, block: int | None = None) -> None:
        blk = self._next_block(block)
        if amount is None:
            existing = self.milestones.get((agreement_id, milestone_id))
            amount = existing[0] if existing else AMOUNT
        data = encode(["uint256"], [amount])
        self._append_log(blk, TOPIC_MILESTONE_APPROVED, [
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            "0x" + milestone_id.to_bytes(32, "big").hex(),
        ], data)

    def refund(self, agreement_id: int, milestone_id: int, amount: int | None = None, block: int | None = None) -> None:
        blk = self._next_block(block)
        if amount is None:
            existing = self.milestones.get((agreement_id, milestone_id))
            amount = existing[0] if existing else AMOUNT
        data = encode(["uint256"], [amount])
        self._append_log(blk, TOPIC_MILESTONE_REFUNDED, [
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            "0x" + milestone_id.to_bytes(32, "big").hex(),
        ], data)

    def _append_log(self, block: int, topic0: str, indexed_topics: list[str], data: bytes) -> None:
        self.logs.append({
            "address": ESCROW,
            "topics": [topic0] + indexed_topics,
            "data": "0x" + data.hex(),
            "blockNumber": hex(block),
            "blockHash": "0x" + f"{block:064x}",
            "transactionHash": "0x" + f"{block * 100 + len(self.logs):064x}",
            "transactionIndex": "0x0",
            "logIndex": hex(len(self.logs)),
            "removed": False,
        })

    async def is_connected(self, show_traceback: bool = False) -> bool:
        return True

    async def make_request(self, method, params):
        self.rpc_calls.append(method)
        if method == "eth_chainId":
            result = hex(self.chain_id)
        elif method == "eth_blockNumber":
            result = hex(self.head)
        elif method == "eth_getBlockByNumber":
            number = int(params[0], 16)
            result = {"number": hex(number), "hash": "0x" + f"{number:064x}", "timestamp": hex(BLOCK_TIME_0 + 12 * number), "transactions": []}
        elif method == "eth_getLogs":
            flt = params[0]
            low, high = int(flt["fromBlock"], 16), int(flt["toBlock"], 16)
            addresses = flt["address"] if isinstance(flt["address"], list) else [flt["address"]]
            self.get_logs_ranges.append((low, high))
            wanted = flt["topics"][0] if isinstance(flt["topics"][0], list) else [flt["topics"][0]]
            wanted_set = {w.lower() for w in wanted}
            result = [log for log in self.logs
                      if low <= int(log["blockNumber"], 16) <= high
                      and log["address"].lower() in {a.lower() for a in addresses}
                      and log["topics"][0].lower() in wanted_set]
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
async def env(pg_schema):
    engine, _schema = pg_schema
    await apply_schema_sql(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    chain = FakeChain()
    w3 = AsyncWeb3(chain)

    def make_indexer(*, start_block=0, batch_size=2000, confirmations=0, cursor=None):
        return EscrowEventIndexer(
            w3, ESCROW, factory, cursor or MemoryCursorStore(),
            start_block=start_block, batch_size=batch_size, confirmations=confirmations,
        )

    return SimpleNamespace(chain=chain, w3=w3, factory=factory, make_indexer=make_indexer)

@pytest.fixture
async def indexer_env(env):
    def build(**kwargs):
        return env.make_indexer(**kwargs)
    return env.chain, env.factory, build


async def milestones(env) -> list[Milestone]:
    async with env.factory() as session:
        return list((await session.execute(select(Milestone).order_by(Milestone.milestone_index))).scalars())


async def count(env, model) -> int:
    async with env.factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def _count(sessions, model):
    async with sessions() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


def lifecycle(chain: FakeChain, *, approve: bool = True) -> int:
    agreement_id = chain.create_agreement()
    chain.fund(agreement_id, 1, AMOUNT, DEADLINE)
    chain.submit(agreement_id, 1, DIGEST)
    if approve:
        chain.approve(agreement_id, 1)
    return agreement_id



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

# New tests, testing events

@requires_db
async def test_agreement_creates_agreement_and_users(env):
    env.chain.create_agreement()

    assert await env.make_indexer().poll_once() == 1

    async with env.factory() as session:
        agreement = (await session.execute(select(Agreement))).scalar_one()
        wallets = {u.wallet_address for u in (await session.execute(select(User))).scalars()}
    assert agreement.chain_id == 31337
    assert int(agreement.onchain_agreement_id) == 1
    assert agreement.status == "CREATED"
    assert wallets == {AsyncWeb3.to_checksum_address(CLIENT), AsyncWeb3.to_checksum_address(CONTRACTOR)}
    assert await count(env, Milestone) == 0
    assert "eth_call" not in env.chain.rpc_calls

@requires_db
async def test_funded_creates_deposited_milestone(env):
    agreement_id = env.chain.create_agreement()
    env.chain.fund(agreement_id, 1, AMOUNT, DEADLINE)

    assert await env.make_indexer().poll_once() == 2

    (m,) = await milestones(env)
    assert m.state == "DEPOSITED"
    assert m.milestone_index == 1
    assert int(m.amount_wei) == AMOUNT
    assert m.deadline == datetime.fromtimestamp(DEADLINE, tz=timezone.utc)
    assert m.submission_ipfs_hash is None
    assert "eth_call" not in env.chain.rpc_calls

@requires_db
async def test_submitted_sets_state_and_cid(env):
    lifecycle(env.chain, approve=False)

    await env.make_indexer().poll_once()

    (m,) = await milestones(env)
    assert m.state == "SUBMITTED"
    assert m.submission_ipfs_hash == CID

@requires_db
async def test_approved_sets_approved_and_keeps_cid(env):
    lifecycle(env.chain)

    assert await env.make_indexer().poll_once() == 4

    (m,) = await milestones(env)
    assert m.state == "APPROVED"
    assert m.submission_ipfs_hash == CID
    assert int(m.amount_wei) == AMOUNT

@requires_db
async def test_refunded_from_deposited(env):
    agreement_id = env.chain.create_agreement()
    env.chain.fund(agreement_id, 1, AMOUNT, DEADLINE)
    env.chain.refund(agreement_id, 1)

    await env.make_indexer().poll_once()

    (m,) = await milestones(env)
    assert m.state == "REFUNDED"
    assert m.submission_ipfs_hash is None

@requires_db
async def test_refunded_from_submitted(env):
    agreement_id = lifecycle(env.chain, approve=False)
    env.chain.refund(agreement_id, 1)

    await env.make_indexer().poll_once()

    (m,) = await milestones(env)
    assert m.state == "REFUNDED"
    assert m.submission_ipfs_hash == CID

@requires_db
async def test_milestones_in_one_agreement_are_independent(env):
    agreement_id = env.chain.create_agreement()
    env.chain.fund(agreement_id, 1, AMOUNT, DEADLINE)
    env.chain.fund(agreement_id, 2, 2 * AMOUNT, DEADLINE)
    env.chain.submit(agreement_id, 2, DIGEST)
    env.chain.approve(agreement_id, 2)
    env.chain.refund(agreement_id, 1)

    await env.make_indexer().poll_once()

    first, second = await milestones(env)
    assert (first.milestone_index, first.state, int(first.amount_wei)) == (1, "REFUNDED", AMOUNT)
    assert (second.milestone_index, second.state, int(second.amount_wei)) == (2, "APPROVED", 2 * AMOUNT)
    assert await count(env, Agreement) == 1


# Dispute and Juror Court testing
@requires_db
async def test_deferred_court_events_cascade_in_same_batch(env):
    """Verifies that if an earlier court event is deferred, subsequent court events in the same batch
    are also deferred until the dispute and draw rows are fully indexed.
    """
    chain = env.chain
    # Fix: pass arbitrator=COURT so the dispute matches the court address used by court logs
    agreement_id = chain.create_agreement(arbitrator=COURT)
    chain.fund(agreement_id, 1, AMOUNT, DEADLINE)
    chain.submit(agreement_id, 1, DIGEST)

    # 1. First sync up to agreement submission
    indexer = EscrowEventIndexer(
        env.w3, ESCROW, env.factory, MemoryCursorStore(), court_addresses=[COURT]
    )
    await indexer.poll_once()

    # 2. Append logs in block 5 in out-of-order sequence within the batch:
    #    Log 0 (Court):  JurorsDrawn (Dispute #1 row does not exist in DB yet)
    #    Log 1 (Escrow): DisputeRaised (Creates Dispute #1 in DB)
    #    Log 2 (Court):  VoteCommitted (Dispute #1 now exists, but JurorDraw row doesn't until JurorsDrawn replays)
    block = 5
    dispute_id = 1
    round_index = 0
    commit_dl = DEADLINE
    reveal_dl = DEADLINE + 300
    commit_hash = bytes(range(32))

    # Log 0: JurorsDrawn
    data_drawn = encode(["address[]", "uint256", "uint256"], [[AsyncWeb3.to_checksum_address(JUROR)], commit_dl, reveal_dl])
    chain.logs.append({
        "address": COURT,
        "topics": [
            TOPIC_JURORS_DRAWN,
            "0x" + dispute_id.to_bytes(32, "big").hex(),
            "0x" + round_index.to_bytes(32, "big").hex(),
        ],
        "data": "0x" + data_drawn.hex(),
        "blockNumber": hex(block),
        "blockHash": "0x" + f"{block:064x}",
        "transactionHash": "0x" + f"{block * 100 + 1:064x}",
        "transactionIndex": "0x0",
        "logIndex": "0x0",
        "removed": False,
    })

    # Log 1: DisputeRaised
    data_raised = encode(["uint256"], [dispute_id])
    chain.logs.append({
        "address": ESCROW,
        "topics": [
            TOPIC_DISPUTE_RAISED,
            "0x" + agreement_id.to_bytes(32, "big").hex(),
            "0x" + (1).to_bytes(32, "big").hex(),  # milestoneId = 1
        ],
        "data": "0x" + data_raised.hex(),
        "blockNumber": hex(block),
        "blockHash": "0x" + f"{block:064x}",
        "transactionHash": "0x" + f"{block * 100 + 2:064x}",
        "transactionIndex": "0x0",
        "logIndex": "0x1",
        "removed": False,
    })

    # Log 2: VoteCommitted
    juror_topic = "0x000000000000000000000000" + JUROR[2:].lower()
    data_commit = encode(["bytes32"], [commit_hash])
    chain.logs.append({
        "address": COURT,
        "topics": [
            TOPIC_VOTE_COMMITTED,
            "0x" + dispute_id.to_bytes(32, "big").hex(),
            "0x" + round_index.to_bytes(32, "big").hex(),
            juror_topic,
        ],
        "data": "0x" + data_commit.hex(),
        "blockNumber": hex(block),
        "blockHash": "0x" + f"{block:064x}",
        "transactionHash": "0x" + f"{block * 100 + 3:064x}",
        "transactionIndex": "0x0",
        "logIndex": "0x2",
        "removed": False,
    })

    chain.head = block

    # Execute poll_once on the batch containing logs 0, 1, 2
    synced = await indexer.poll_once()
    assert synced == 3

    # Verify that VoteCommitted was not lost: committed_at must be populated on the JurorDraw row
    async with env.factory() as session:
        from app.db.models import JurorDraw
        draw = (await session.execute(select(JurorDraw))).scalar_one()
        assert draw.committed_at is not None