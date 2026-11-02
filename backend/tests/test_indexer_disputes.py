"""Indexer: escrow dispute events, court events, the chain_events timeline and notifications."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from eth_abi import encode
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from web3 import AsyncWeb3

from app.chain.abi import COURT_EVENTS, ESCROW_EVENTS, topic0
from app.core.ids import dispute_uuid, milestone_uuid
from app.db.models import ChainEvent, Dispute, JurorDraw, Milestone, VotingRound
from app.indexer.worker import EscrowEventIndexer, MemoryCursorStore, cursor_key, IndexerSettings
from tests.conftest import apply_schema_sql, requires_db
from tests.test_worker import AMOUNT, BLOCK_TIME_0, CLIENT, CONTRACTOR, DEADLINE, DIGEST, ESCROW, FakeChain

pytestmark = requires_db  # (the pure-function test at the end is skipped too without a DB)

COURT = "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512"
OTHER_COURT = "0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0"
JUROR_A = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
JUROR_B = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
PHASE = {"WAITING": 0, "COMMIT": 1, "REVEAL": 2, "APPEAL": 3, "RESOLVED": 4}


def _word(value: int) -> str:
    return "0x" + value.to_bytes(32, "big").hex()


def _addr(value: str) -> str:
    return "0x" + "00" * 12 + value[2:].lower()


class CourtChain(FakeChain):
    """FakeChain plus the escrow's dispute events and the court's events (emitted from COURT)."""

    def log(self, address: str, name: str, indexed: list[str], data: bytes = b"", block: int | None = None) -> None:
        entry = ESCROW_EVENTS.get(name) or COURT_EVENTS[name]
        blk = self._next_block(block)
        self._append_log(blk, topic0(entry), indexed, data)
        self.logs[-1]["address"] = address

    def raise_dispute(self, agreement_id: int, milestone_id: int, dispute_id: int, block: int, court: str = COURT,
                      deadline: int = DEADLINE) -> None:
        # Same order as MilestoneEscrow.raiseDispute: the court's createDispute logs come first.
        self.phase(dispute_id, 0, "WAITING", deadline, block=block, court=court)
        self.log(ESCROW, "DisputeRaised", [_word(agreement_id), _word(milestone_id)],
                 encode(["uint256"], [dispute_id]), block=block)
        key = (agreement_id, milestone_id)
        amount, deadline_, _state, digest, _ = self.milestones[key]
        self.milestones[key] = (amount, deadline_, 4, digest, dispute_id)

    def phase(self, dispute_id: int, round_: int, phase: str, deadline: int, block: int | None = None,
              court: str = COURT) -> None:
        self.log(court, "PhaseChanged", [_word(dispute_id), _word(round_)],
                 encode(["uint8", "uint256"], [PHASE[phase], deadline]), block=block)

    def round_started(self, dispute_id: int, round_: int, jurors: dict[str, int], commit: int, reveal: int,
                      block: int | None = None) -> None:
        blk = self._next_block(block)
        for juror, votes in jurors.items():
            self.log(COURT, "JurorDrawn", [_word(dispute_id), _word(round_), _addr(juror)],
                     encode(["uint256"], [votes]), block=blk)
        self.log(COURT, "RoundStarted", [_word(dispute_id), _word(round_)],
                 encode(["uint256", "uint256", "uint256"], [sum(jurors.values()), commit, reveal]), block=blk)
        self.phase(dispute_id, round_, "COMMIT", commit, block=blk)

    def juror_event(self, name: str, dispute_id: int, round_: int, juror: str, value: int | None = None,
                    block: int | None = None) -> None:
        data = b"" if value is None else encode(["uint256"], [value])
        self.log(COURT, name, [_word(dispute_id), _word(round_), _addr(juror)], data, block=block)

    def rule(self, agreement_id: int, milestone_id: int, dispute_id: int, ruling: int, round_: int = 0) -> None:
        blk = self._next_block()
        self.phase(dispute_id, round_, "RESOLVED", 0, block=blk)
        self.log(ESCROW, "RulingExecuted", [_word(agreement_id), _word(milestone_id)],
                 encode(["uint256"], [ruling]), block=blk)


class RecordingPublisher:
    def __init__(self, fail: bool = False):
        self.messages = []
        self.fail = fail

    async def publish(self, messages):
        if self.fail:
            raise ConnectionError("redis down")
        self.messages.extend(messages)


@pytest.fixture
async def court_env(pg_schema):
    engine, _ = pg_schema
    await apply_schema_sql(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    chain = CourtChain()
    w3 = AsyncWeb3(chain)
    publisher = RecordingPublisher()

    def make(courts=(COURT,), **kwargs):
        return EscrowEventIndexer(w3, ESCROW, factory, kwargs.pop("cursor", MemoryCursorStore()),
                                  court_addresses=courts, publisher=kwargs.pop("publisher", publisher), **kwargs)

    return SimpleNamespace(chain=chain, factory=factory, make=make, publisher=publisher)


async def _dispute(env, onchain_id=1, court=COURT):
    async with env.factory() as session:
        return (await session.execute(select(Dispute).where(
            Dispute.arbitrator_dispute_id == onchain_id, Dispute.arbitrator_address == court))).scalar_one_or_none()


async def _count(env, model, *where):
    async with env.factory() as session:
        return (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


def _setup_submitted(chain: CourtChain) -> int:
    agreement_id = chain.create_agreement(arbitrator=COURT)
    chain.fund(agreement_id, 1, AMOUNT, DEADLINE)
    chain.submit(agreement_id, 1, DIGEST)
    return agreement_id


async def test_raise_dispute_creates_the_dispute_even_though_court_logs_come_first(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10, deadline=DEADLINE + 100)

    assert await court_env.make().poll_once() == 5

    dispute = await _dispute(court_env)
    assert dispute.id == dispute_uuid(31337, COURT, 1)
    assert dispute.milestone_id == milestone_uuid(31337, ESCROW, agreement_id, 1)
    assert (dispute.state, dispute.current_round, dispute.subcourt_id) == ("WAITING", 1, 0)
    assert dispute.phase_deadline == datetime.fromtimestamp(DEADLINE + 100, tz=timezone.utc)
    async with court_env.factory() as session:
        milestone = await session.get(Milestone, dispute.milestone_id)
        events = (await session.execute(select(ChainEvent).order_by(ChainEvent.block_number, ChainEvent.log_index)))
        events = list(events.scalars())
    assert milestone.state == "DISPUTED"
    assert [e.event_name for e in events][-2:] == ["PhaseChanged", "DisputeRaised"]
    assert all(e.dispute_id == dispute.id for e in events[-2:])
    assert events[-1].block_timestamp == datetime.fromtimestamp(BLOCK_TIME_0 + 12 * 10, tz=timezone.utc)
    assert events[-1].payload == {"agreementId": agreement_id, "milestoneId": 1, "disputeId": 1}


async def test_full_court_lifecycle_with_an_appeal(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.round_started(1, 0, {JUROR_A: 2, JUROR_B: 1}, commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    chain.juror_event("VoteCommitted", 1, 0, JUROR_A, block=12)
    chain.juror_event("VoteCommitted", 1, 0, JUROR_B, block=12)
    chain.phase(1, 0, "REVEAL", DEADLINE + 20, block=13)
    chain.juror_event("VoteRevealed", 1, 0, JUROR_A, value=2, block=14)
    chain.phase(1, 0, "APPEAL", DEADLINE + 30, block=15)
    chain.juror_event("JurorSlashed", 1, 0, JUROR_B, value=5 * 10**17, block=15)
    indexer = court_env.make()
    await indexer.poll_once()

    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.current_round) == ("APPEAL", 1)
    async with court_env.factory() as session:
        (rnd,) = (await session.execute(select(VotingRound))).scalars()
        draws = {d.drawn_votes: d for d in (await session.execute(select(JurorDraw))).scalars()}
    assert (rnd.round_index, rnd.drawn_juror_count, rnd.appealed) == (0, 3, False)
    assert rnd.appeal_deadline == datetime.fromtimestamp(DEADLINE + 30, tz=timezone.utc)
    a, b = draws[2], draws[1]
    assert a.committed_at == datetime.fromtimestamp(BLOCK_TIME_0 + 12 * 12, tz=timezone.utc)
    assert (a.vote_choice, a.revealed_at is not None, a.slashed_amount) == (2, True, None)
    assert (b.revealed_at, b.slashed_amount) == (None, 5 * 10**17)

    # Appeal: round 1 is drawn, then the court rules and the escrow executes the ruling.
    chain.round_started(1, 1, {JUROR_A: 3, JUROR_B: 2}, commit=DEADLINE + 40, reveal=DEADLINE + 50, block=16)
    await indexer.poll_once()
    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.current_round) == ("COMMIT", 2)
    assert await _count(court_env, VotingRound, VotingRound.appealed.is_(True)) == 1
    assert await _count(court_env, JurorDraw) == 4

    chain.rule(agreement_id, 1, dispute_id=1, ruling=2, round_=1)
    await indexer.poll_once()
    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.winning_ruling, dispute.phase_deadline) == ("RESOLVED", 2, None)
    async with court_env.factory() as session:
        assert (await session.get(Milestone, dispute.milestone_id)).state == "RESOLVED"


async def test_replaying_court_events_never_moves_a_dispute_backwards(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.round_started(1, 0, {JUROR_A: 1}, commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    chain.phase(1, 0, "REVEAL", DEADLINE + 20, block=12)
    await court_env.make().poll_once()
    await court_env.make().poll_once()  # fresh cursor: replays everything from block 0

    dispute = await _dispute(court_env)
    assert dispute.state == "REVEAL"
    assert await _count(court_env, Dispute) == 1 and await _count(court_env, JurorDraw) == 1
    assert await _count(court_env, ChainEvent) == len(chain.logs)  # one timeline row per log, no duplicates


async def test_subcourt_comes_from_the_arbitrator_extra_data(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    client, contractor, arbitrator, _extra, count = chain.agreements[agreement_id]
    chain.agreements[agreement_id] = (client, contractor, arbitrator, (5).to_bytes(32, "big") + b"\x00" * 32, count)
    chain.raise_dispute(agreement_id, 1, dispute_id=3, block=10)
    await court_env.make().poll_once()
    assert (await _dispute(court_env, 3)).subcourt_id == 5


async def test_unknown_or_untrusted_court_events_are_ignored(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.phase(99, 0, "COMMIT", DEADLINE, block=11)                           # never raised via our escrow
    chain.phase(1, 0, "COMMIT", DEADLINE, block=12, court=OTHER_COURT)         # not a configured court
    synced = await court_env.make().poll_once()
    assert synced == 5  # agreement, fund, submit, PhaseChanged(WAITING), DisputeRaised
    assert (await _dispute(court_env)).state == "WAITING"

    # Without any configured court, court topics are not even requested.
    plain = CourtChain()
    indexer = EscrowEventIndexer(AsyncWeb3(plain), ESCROW, court_env.factory, MemoryCursorStore())
    assert all(t in {topic0(e) for e in ESCROW_EVENTS.values()} for t in indexer.topics)


async def test_notifications_carry_participants_and_failures_do_not_block_indexing(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.round_started(1, 0, {JUROR_A: 1}, commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    await court_env.make().poll_once()

    by_event = {}
    for message in court_env.publisher.messages:
        by_event.setdefault(message["event"], message)
    assert set(by_event["MilestoneFunded"]["participants"]) == {CLIENT, CONTRACTOR}
    assert set(by_event["JurorDrawn"]["participants"]) == {CLIENT, CONTRACTOR, JUROR_A}
    assert by_event["DisputeRaised"]["dispute_id"] == str(dispute_uuid(31337, COURT, 1))
    assert by_event["MilestoneFunded"]["data"]["amount"] == str(AMOUNT)  # > 2^53: string for JavaScript

    broken = court_env.make(publisher=RecordingPublisher(fail=True))
    chain.juror_event("VoteCommitted", 1, 0, JUROR_A, block=12)
    assert await broken.poll_once() > 0  # Redis being down never stops the database mirror


def test_cursor_key_changes_when_a_court_is_added():
    base = IndexerSettings(rpc_url="x", contract_address=ESCROW, database_url="y")
    with_court = IndexerSettings(rpc_url="x", contract_address=ESCROW, database_url="y", court_addresses=(COURT,))
    assert cursor_key(31337, base) == f"indexer:31337:{ESCROW.lower()}:escrow_events:last_block"
    assert cursor_key(31337, with_court) != cursor_key(31337, base)


def test_dispute_uuid_matches_the_frontend_mirror():
    # Same vector as frontend/src/lib/ids.ts disputeUuid(31337, COURT, 1n): keep both derivations in sync.
    import uuid

    assert dispute_uuid(31337, COURT, 1) == uuid.UUID("e130d215-c5be-5fbf-a1bf-4b9108e2eb9b")
    assert dispute_uuid(31337, COURT.lower(), 1) == dispute_uuid(31337, COURT, 1)