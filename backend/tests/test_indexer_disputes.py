"""Indexer: escrow dispute events, JurorCourt events, chain_events timeline, and notifications."""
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

pytestmark = requires_db

COURT = "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512"
OTHER_COURT = "0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0"
JUROR_A = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
JUROR_B = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
JUROR_C = "0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65"


def _word(value: int) -> str:
    return "0x" + value.to_bytes(32, "big").hex()


def _addr(value: str) -> str:
    return "0x" + "00" * 12 + value[2:].lower()


class CourtChain(FakeChain):
    """FakeChain simulating MilestoneEscrow and JurorCourt multi-tier events."""

    def log(self, address: str, name: str, indexed: list[str], data: bytes = b"", block: int | None = None) -> None:
        entry = ESCROW_EVENTS.get(name) or COURT_EVENTS[name]
        blk = self._next_block(block)
        self._append_log(blk, topic0(entry), indexed, data)
        self.logs[-1]["address"] = address

    def raise_dispute(self, agreement_id: int, milestone_id: int, dispute_id: int, block: int, court: str = COURT,
                      fee: int = 300_000_000_000_000_000) -> None:
        blk = self._next_block(block)
        # JurorCourt.createDispute emits DisputeCreated first
        self.log(court, "DisputeCreated", [_word(dispute_id), _addr(ESCROW)], encode(["uint256"], [fee]), block=blk)
        self.log(ESCROW, "DisputeRaised", [_word(agreement_id), _word(milestone_id)],
                 encode(["uint256"], [dispute_id]), block=blk)
        key = (agreement_id, milestone_id)
        amount, deadline_, _state, digest, _ = self.milestones[key]
        self.milestones[key] = (amount, deadline_, 4, digest, dispute_id)

    def draw_jurors(self, dispute_id: int, round_index: int, drawn_jurors: list[str], commit: int, reveal: int,
                    block: int | None = None, court: str = COURT) -> None:
        juror_addrs = [AsyncWeb3.to_checksum_address(j) for j in drawn_jurors]
        data = encode(["address[]", "uint256", "uint256"], [juror_addrs, commit, reveal])
        self.log(court, "JurorsDrawn", [_word(dispute_id), _word(round_index)], data, block=block)

    def commit_vote(self, dispute_id: int, round_index: int, juror: str, commit_hash: bytes = b"\x01" * 32,
                    block: int | None = None, court: str = COURT) -> None:
        self.log(court, "VoteCommitted", [_word(dispute_id), _word(round_index), _addr(juror)],
                 encode(["bytes32"], [commit_hash]), block=block)

    def reveal_vote(self, dispute_id: int, round_index: int, juror: str, ruling: int, block: int | None = None,
                    court: str = COURT) -> None:
        self.log(court, "VoteRevealed", [_word(dispute_id), _word(round_index), _addr(juror)],
                 encode(["uint256"], [ruling]), block=block)

    def appeal(self, dispute_id: int, new_round_index: int, fee: int = 600_000_000_000_000_000,
               block: int | None = None, court: str = COURT) -> None:
        self.log(court, "DisputeAppealed", [_word(dispute_id), _word(new_round_index)],
                 encode(["uint256"], [fee]), block=block)

    def rule(self, agreement_id: int, milestone_id: int, dispute_id: int, ruling: int, tied: bool = False,
             court: str = COURT) -> None:
        blk = self._next_block()
        self.log(court, "RulingFinalized", [_word(dispute_id)], encode(["uint256", "bool"], [ruling, tied]), block=blk)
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


async def test_raise_dispute_creates_dispute_and_draws_jurors(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.draw_jurors(1, 1, [JUROR_A, JUROR_B, JUROR_C], commit=DEADLINE + 100, reveal=DEADLINE + 200, block=11)

    assert await court_env.make().poll_once() == 6

    dispute = await _dispute(court_env)
    assert dispute.id == dispute_uuid(31337, COURT, 1)
    assert dispute.milestone_id == milestone_uuid(31337, ESCROW, agreement_id, 1)
    assert (dispute.state, dispute.current_round) == ("COMMIT", 1)
    assert dispute.phase_deadline == datetime.fromtimestamp(DEADLINE + 100, tz=timezone.utc)

    async with court_env.factory() as session:
        milestone = await session.get(Milestone, dispute.milestone_id)
        events = list((await session.execute(select(ChainEvent).order_by(ChainEvent.block_number, ChainEvent.log_index))).scalars())
        (rnd,) = (await session.execute(select(VotingRound))).scalars()
        draws = (await session.execute(select(JurorDraw))).scalars().all()

    assert milestone.state == "DISPUTED"
    assert [e.event_name for e in events][-3:] == ["DisputeCreated", "DisputeRaised", "JurorsDrawn"]
    assert rnd.round_index == 1 and rnd.drawn_juror_count == 3
    assert len(draws) == 3


async def test_full_court_lifecycle_with_commit_reveal_and_appeal(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.draw_jurors(1, 1, [JUROR_A, JUROR_B, JUROR_C], commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    chain.commit_vote(1, 1, JUROR_A, block=12)
    chain.commit_vote(1, 1, JUROR_B, block=12)
    chain.reveal_vote(1, 1, JUROR_A, ruling=1, block=14)
    chain.appeal(1, new_round_index=2, block=15)

    indexer = court_env.make()
    await indexer.poll_once()

    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.current_round) == ("APPEAL", 2)

    async with court_env.factory() as session:
        (rnd,) = (await session.execute(select(VotingRound).where(VotingRound.round_index == 1))).scalars()
        draw_a = (await session.execute(select(JurorDraw).where(JurorDraw.round_index == 1, JurorDraw.vote_choice == 1))).scalar_one()

    assert rnd.appealed is True
    assert draw_a.committed_at is not None and draw_a.revealed_at is not None

    # Round 2: 6 jurors drawn
    chain.draw_jurors(1, 2, [JUROR_A, JUROR_B, JUROR_C, JUROR_A, JUROR_B, JUROR_C], commit=DEADLINE + 40, reveal=DEADLINE + 50, block=16)
    await indexer.poll_once()
    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.current_round) == ("COMMIT", 2)

    chain.rule(agreement_id, 1, dispute_id=1, ruling=1)
    await indexer.poll_once()
    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.winning_ruling, dispute.phase_deadline) == ("RESOLVED", 1, None)

    async with court_env.factory() as session:
        assert (await session.get(Milestone, dispute.milestone_id)).state == "RESOLVED"


async def test_replaying_court_events_is_idempotent(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.draw_jurors(1, 1, [JUROR_A, JUROR_B, JUROR_C], commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    await court_env.make().poll_once()
    await court_env.make().poll_once()

    dispute = await _dispute(court_env)
    assert dispute.state == "COMMIT"
    assert await _count(court_env, Dispute) == 1 and await _count(court_env, JurorDraw) == 3
    assert await _count(court_env, ChainEvent) == len(chain.logs)


async def test_unknown_or_untrusted_court_events_are_ignored(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.draw_jurors(99, 1, [JUROR_A], commit=DEADLINE, reveal=DEADLINE, block=11)
    chain.draw_jurors(1, 1, [JUROR_A], commit=DEADLINE, reveal=DEADLINE, block=12, court=OTHER_COURT)

    synced = await court_env.make().poll_once()
    assert synced == 5  # agreement, fund, submit, DisputeCreated + DisputeRaised (Now separate)
    assert (await _dispute(court_env)).state == "WAITING"


async def test_notifications_carry_participants_and_failures_do_not_block_indexing(court_env):
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    chain.raise_dispute(agreement_id, 1, dispute_id=1, block=10)
    chain.draw_jurors(1, 1, [JUROR_A], commit=DEADLINE + 10, reveal=DEADLINE + 20, block=11)
    await court_env.make().poll_once()

    by_event = {}
    for message in court_env.publisher.messages:
        if message["type"] == "chain_event":  # notifications and chat pushes travel on the same channel
            by_event.setdefault(message["event"], message)

    assert set(by_event["MilestoneFunded"]["participants"]) == {CLIENT, CONTRACTOR}
    assert set(by_event["JurorsDrawn"]["participants"]) == {CLIENT, CONTRACTOR, AsyncWeb3.to_checksum_address(JUROR_A)}

    broken = court_env.make(publisher=RecordingPublisher(fail=True))
    chain.commit_vote(1, 1, JUROR_A, block=12)
    assert await broken.poll_once() > 0

async def test_catch_up_does_not_reopen_a_resolved_dispute(court_env):
    """JurorCourt draws round 0 inside createDispute, so its logs precede the escrow's DisputeRaised and are
    retried at the end of the batch. Indexing the whole lifecycle in one batch must still end RESOLVED."""
    chain = court_env.chain
    agreement_id = _setup_submitted(chain)
    blk = 10
    jurors = [AsyncWeb3.to_checksum_address(j) for j in (JUROR_A, JUROR_B, JUROR_C)]
    chain.log(COURT, "DisputeCreated", [_word(1), _addr(ESCROW)], encode(["uint256"], [10**16]), block=blk)
    chain.log(COURT, "JurorsDrawn", [_word(1), _word(0)],
              encode(["address[]", "uint256", "uint256"], [jurors, DEADLINE + 10, DEADLINE + 20]), block=blk)
    chain.log(ESCROW, "DisputeRaised", [_word(agreement_id), _word(1)], encode(["uint256"], [1]), block=blk)
    chain.appeal(1, new_round_index=1, block=12)
    chain.draw_jurors(1, 1, [JUROR_A, JUROR_B, JUROR_C], commit=DEADLINE + 40, reveal=DEADLINE + 50, block=12)
    chain.rule(agreement_id, 1, dispute_id=1, ruling=2)

    await court_env.make().poll_once()

    dispute = await _dispute(court_env)
    assert (dispute.state, dispute.current_round, dispute.winning_ruling) == ("RESOLVED", 1, 2)
    async with court_env.factory() as session:
        rounds = (await session.execute(select(VotingRound).order_by(VotingRound.round_index))).scalars().all()
    assert [(r.round_index, r.appealed) for r in rounds] == [(0, True), (1, False)]
