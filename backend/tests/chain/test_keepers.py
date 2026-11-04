"""BullMQ keepers against a live Anvil chain: scheduling from events, deadline execution, idempotency."""
import asyncio
import contextlib
import time

from types import SimpleNamespace

import pytest
from bullmq import Queue, Worker
from eth_account import Account
from eth_utils import keccak
from redis.asyncio import Redis

from app.chain.abi import phase_name
from app.keepers import jobs
from app.keepers.processor import KeeperProcessor
from app.keepers.scheduler import KeeperScheduler, cursor_key
from app.keepers.settings import ANVIL_KEEPER_KEY, KeeperSettings
from app.keepers.tx import TxSender
from tests.chain.conftest import wait_for

pytestmark = pytest.mark.chain

CLIENT, CONTRACTOR, JUROR_A, JUROR_B = 0, 1, 2, 3
ONE_ETH = 10**18
FEE = 10**15
ZERO = "0x" + "00" * 20


def test_job_ids_are_deterministic_and_colon_free():
    name, data, job_id = jobs.phase_transition(31337, "0xAbC", 7, 0, "COMMIT", 1_800_000_000)
    assert name == jobs.PHASE_TRANSITION and ":" not in job_id
    assert job_id == jobs.phase_transition(31337, "0xabc", 7, 0, "COMMIT", 1_800_000_000)[2]
    assert data == {"chain_id": 31337, "court": "0xAbC", "dispute_id": 7, "round": 0, "phase": "COMMIT",
                    "deadline": 1_800_000_000}
    assert jobs.default_settlement(1, "0xE", 1, 2, 3)[2] != jobs.default_settlement(1, "0xE", 1, 3, 3)[2]


def test_settings_validation(monkeypatch):
    for name in ("ESCROW_CONTRACT_ADDRESS", "REDIS_URL", "KEEPER_PRIVATE_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="ESCROW_CONTRACT_ADDRESS, REDIS_URL, KEEPER_PRIVATE_KEY"):
        KeeperSettings.from_env()
    monkeypatch.setenv("ESCROW_CONTRACT_ADDRESS", ZERO)
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("ARBITRATOR_CONTRACT_ADDRESS", f"{ZERO},0x" + "11" * 20)
    settings = KeeperSettings.from_env(require_key=False)
    assert settings.court_addresses == (ZERO, "0x" + "11" * 20) and settings.queue_name == "escrow-keepers"


@pytest.fixture
async def keepers(chain, redis_url):
    """Deploys KeeperTestEscrow + MockCourt and returns a harness to run the scheduler and a BullMQ worker."""
    court = await chain.deploy("MockCourt", FEE, 2, 4, 6, 2)  # evidence, commit, reveal, appeal periods (s)
    escrow = await chain.deploy("KeeperTestEscrow")
    await chain.send(court.functions.setJurorPool([chain.address(JUROR_A), chain.address(JUROR_B)], [2, 1]), 0)
    settings = KeeperSettings(rpc_url=chain.url, escrow_address=escrow.address, redis_url=redis_url,
                              private_key=ANVIL_KEEPER_KEY, court_addresses=(court.address,),
                              queue_name=f"keepers-{time.time_ns()}", grace_seconds=0.3, max_attempts=4,
                              backoff_ms=300)
    queue = Queue(settings.queue_name, {"connection": redis_url})
    redis = Redis.from_url(redis_url, decode_responses=True)
    scheduler = KeeperScheduler(chain.w3, queue, settings, redis)
    keeper = Account.from_key(ANVIL_KEEPER_KEY)
    processor = KeeperProcessor(chain.w3, TxSender(chain.w3, keeper), grace_seconds=settings.grace_seconds)
    state = SimpleNamespace(chain=chain, court=court, escrow=escrow, settings=settings, queue=queue,
                            scheduler=scheduler, processor=processor, keeper=keeper, worker=None, results={})
    stop = asyncio.Event()

    async def schedule_loop():
        while not stop.is_set():
            await scheduler.poll_once()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), 0.2)

    def start():
        state.worker = Worker(settings.queue_name, processor, {"connection": redis_url, "concurrency": 1})
        state.worker.on("completed", lambda job, result: state.results.setdefault(job.id, result))
        state.loop = asyncio.create_task(schedule_loop())

    state.start = start
    yield state
    stop.set()
    if state.worker is not None:
        await state.loop
        await state.worker.close()
    await queue.close()
    await redis.aclose()


async def _fund(k, deadline_in: int, amount: int = ONE_ETH, arbitrator=None) -> int:
    await k.chain.send(k.escrow.functions.createAgreement(k.chain.address(CONTRACTOR), arbitrator or ZERO, b""), CLIENT)
    agreement_id = await k.escrow.functions.agreementCount().call()
    now = await k.chain.now()
    deadline = now + deadline_in
    await k.chain.send(k.escrow.functions.fundMilestone(agreement_id, 1, deadline), CLIENT, value=amount)
    return agreement_id


async def _job_states(queue: Queue) -> dict[str, int]:
    return await queue.getJobCounts("waiting", "active", "delayed", "completed", "failed")


# ----------------------------------------------------------------------------------- milestone deadlines
async def test_undelivered_milestone_is_refunded_by_the_keeper_after_its_deadline(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=3)
    assert await k.scheduler.poll_once() == 1
    (job,) = await k.queue.getJobs(["delayed"])
    assert job.name == jobs.DEFAULT_SETTLEMENT and job.data["agreement_id"] == agreement_id
    assert 500 <= job.delay <= 6_300 # fires at the deadline (+ grace), not immediately

    client_before = await k.chain.balance(CLIENT)
    k.start()
    state = await wait_for(lambda: _milestone_state(k, agreement_id, 1, expected="REFUNDED"), timeout=20,
                           message="keeper refund")
    assert state == "REFUNDED"
    assert await k.chain.balance(CLIENT) - client_before == ONE_ETH  # the keeper paid the gas, not the client
    result = await wait_for(lambda: _result(k, job.id), timeout=5, message="job result")
    assert result["status"] == "executed" and result["state"] == "DEPOSITED"
    assert 0 < result["seconds_after_deadline"] < 120  # spec: phase calls within 120 s of expiry


async def test_delivered_or_closed_milestones_are_left_alone(keepers):
    k = keepers
    delivered = await _fund(k, deadline_in=2)
    await k.chain.send(k.escrow.functions.submitMilestone(delivered, 1, keccak(text="work")), CONTRACTOR)
    approved = await _fund(k, deadline_in=2)
    await k.chain.send(k.escrow.functions.submitMilestone(approved, 1, keccak(text="work")), CONTRACTOR)
    await k.chain.send(k.escrow.functions.approveMilestone(approved, 1), CLIENT)
    k.start()
    await wait_for(lambda: _completed(k, 2), timeout=20, message="two completed jobs")
    statuses = sorted(r["status"] for r in k.results.values())
    assert statuses == ["not_settleable", "stale"]
    assert await _milestone_state(k, delivered, 1) == "SUBMITTED"


async def test_escrow_without_default_settlement_is_reported_unsupported(chain, redis_url):
    escrow = await chain.deploy("MilestoneEscrow")  # the current production contract: no executeDefaultSettlement
    await chain.send(escrow.functions.createAgreement(chain.address(CONTRACTOR), ZERO, b""), CLIENT)
    deadline = await chain.now() + 10  # Changed from + 1 to + 10
    await chain.send(escrow.functions.fundMilestone(1, 1, deadline), CLIENT, value=ONE_ETH)
    keeper = Account.from_key(ANVIL_KEEPER_KEY)
    processor = KeeperProcessor(chain.w3, TxSender(chain.w3, keeper), grace_seconds=0)
    await wait_for(lambda: _chain_past(processor, deadline), timeout=15, message="deadline on the chain clock")
    name, data, _ = jobs.default_settlement(31337, escrow.address, 1, 1, deadline)
    nonce_before = await chain.w3.eth.get_transaction_count(keeper.address)
    result = await processor(SimpleNamespace(name=name, data=data, id="j"), "token")
    assert result["status"] == "unsupported"
    assert await chain.w3.eth.get_transaction_count(keeper.address) == nonce_before  # no transaction sent


# --------------------------------------------------------------------------------------- dispute phases
async def test_keepers_drive_a_dispute_from_evidence_to_ruling(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=600, arbitrator=k.court.address)
    await k.chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="work")), CONTRACTOR)
    contractor_before = await k.chain.balance(CONTRACTOR)
    await k.chain.send(k.escrow.functions.raiseDispute(agreement_id, 1), CLIENT, value=FEE)
    k.start()

    await wait_for(lambda: _phase(k, "COMMIT"), timeout=20, message="draw + commit phase")
    salt = keccak(text="juror-a-salt")
    commitment = keccak(int(2).to_bytes(32, "big") + salt)
    await k.chain.send(k.court.functions.commitVote(1, commitment), JUROR_A)
    await k.chain.send(k.court.functions.commitVote(1, keccak(text="never revealed")), JUROR_B)

    await wait_for(lambda: _phase(k, "REVEAL"), timeout=20, message="reveal phase")
    await k.chain.send(k.court.functions.revealVote(1, 2, salt), JUROR_A)  # juror B stalls

    await wait_for(lambda: _phase(k, "RESOLVED"), timeout=30, message="appeal window expiry and ruling")
    assert await _milestone_state(k, agreement_id, 1) == "RESOLVED"
    assert await k.chain.balance(CONTRACTOR) - contractor_before == ONE_ETH  # ruling 2: contractor wins
    assert await k.court.functions.slashedOf(1, 0, k.chain.address(JUROR_B)).call() is True
    assert await k.court.functions.slashedOf(1, 0, k.chain.address(JUROR_A)).call() is False

    await wait_for(lambda: _completed(k, 5), timeout=10, message="all keeper jobs")
    executed = [r for r in k.results.values() if r["status"] == "executed"]
    assert sorted(r.get("from_phase", "SLASH") for r in executed) == ["APPEAL", "COMMIT", "REVEAL", "SLASH",
                                                                      "WAITING"]
    assert all(0 < r["seconds_after_deadline"] < 120 for r in executed)
    assert (await _job_states(k.queue))["failed"] == 0


async def test_jobs_are_idempotent_rescans_and_manual_advances(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=600, arbitrator=k.court.address)
    await k.chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="work")), CONTRACTOR)
    await k.chain.send(k.escrow.functions.raiseDispute(agreement_id, 1), CLIENT, value=FEE)
    await k.scheduler.poll_once()
    await k.scheduler.rewind()  # a full re-scan must not duplicate jobs
    await k.scheduler.poll_once()
    counts = await _job_states(k.queue)
    assert counts["delayed"] == 2  # milestone deadline + evidence-phase transition, each exactly once

    # Someone (e.g. a party) advances the phase before the keeper does: the keeper's job turns stale.
    _phase_value, _round, evidence_deadline = await k.court.functions.currentPhase(1).call()
    await wait_for(lambda: _chain_past(k.processor, evidence_deadline), timeout=15, message="evidence deadline")
    await k.chain.send(k.court.functions.executePhaseTransition(1), CLIENT)
    k.start()
    await wait_for(lambda: _status_seen(k, "stale"), timeout=20, message="stale job")
    assert await k.court.functions.transitionCalls().call() >= 1


async def test_a_job_that_fires_early_goes_back_to_sleep(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=4)
    name, data, job_id = jobs.default_settlement(31337, k.escrow.address, agreement_id, 1, int(time.time()) - 60)
    await k.queue.add(name, data, {"jobId": job_id})  # wrong (past) deadline in the payload: fires at once
    k.start()
    await wait_for(lambda: _milestone_state(k, agreement_id, 1, expected="REFUNDED"), timeout=20,
                   message="refund after the real deadline")
    refunded_at = await k.chain.now()
    _amount, deadline, *_ = await k.escrow.functions.getMilestone(agreement_id, 1).call()
    assert refunded_at > deadline  # the on-chain deadline was respected, not the payload's


async def test_scheduler_ignores_untrusted_courts_and_resolved_phases(keepers, chain):
    k = keepers
    rogue = await chain.deploy("MockCourt", FEE, 1, 1, 1, 1)  # not in ARBITRATOR_CONTRACT_ADDRESS
    agreement_id = await _fund(k, deadline_in=600, arbitrator=rogue.address)
    await k.chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="work")), CONTRACTOR)
    await k.chain.send(k.escrow.functions.raiseDispute(agreement_id, 1), CLIENT, value=FEE)
    assert await k.scheduler.poll_once() == 1  # only the milestone deadline; the rogue court is not watched
    assert cursor_key(31337, k.settings).startswith("keeper:31337:")


# ------------------------------------------------------------------------------------------------ helpers
async def _milestone_state(k, agreement_id, milestone_id, expected=None):
    from app.chain.abi import ESCROW_MILESTONE_STATES

    _amount, _deadline, state, *_ = await k.escrow.functions.getMilestone(agreement_id, milestone_id).call()
    name = ESCROW_MILESTONE_STATES[state]
    return name if expected is None or name == expected else None


async def _phase(k, expected):
    phase, _round, _deadline = await k.court.functions.currentPhase(1).call()
    return phase_name(phase) == expected


async def _result(k, job_id):
    return k.results.get(job_id)


async def _completed(k, n):
    return len(k.results) >= n


async def _chain_past(processor, deadline):
    return await processor.chain_time() > deadline


async def _status_seen(k, status):
    return any(r["status"] == status for r in k.results.values())


# ------------------------------------------------------------------------------------------- CLI process
async def test_cli_runs_scheduler_and_worker_together_and_reports_status(chain, redis_url, monkeypatch, capsys):
    """The `python -m app.keepers` entry points: both roles in one process, clean shutdown, `status` output."""
    from app.keepers import __main__ as cli

    escrow = await chain.deploy("KeeperTestEscrow")
    await chain.send(escrow.functions.createAgreement(chain.address(CONTRACTOR), ZERO, b""), CLIENT)
    await chain.send(escrow.functions.fundMilestone(1, 1, await chain.now() + 2), CLIENT, value=ONE_ETH)
    settings = KeeperSettings(rpc_url=chain.url, escrow_address=escrow.address, redis_url=redis_url,
                              private_key=ANVIL_KEEPER_KEY, queue_name=f"cli-{time.time_ns()}", grace_seconds=0.3,
                              poll_interval=0.2)
    stop = asyncio.Event()
    runner = asyncio.gather(cli.run_scheduler(settings, stop, rescan=True), cli.run_worker(settings, stop))

    async def refunded():
        _amount, _deadline, state, *_ = await escrow.functions.getMilestone(1, 1).call()
        return state == 6

    try:
        await wait_for(refunded, timeout=20, message="refund by the CLI keeper")
    finally:
        stop.set()
        await asyncio.wait_for(runner, timeout=20)

    await cli.print_status(settings)
    status = capsys.readouterr().out
    assert '"completed": 1' in status and '"failed": 0' in status

    for name, value in {"ESCROW_CONTRACT_ADDRESS": escrow.address, "REDIS_URL": redis_url,
                        "KEEPER_QUEUE_NAME": settings.queue_name}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("sys.argv", ["app.keepers", "status"])
    await asyncio.to_thread(cli.main)  # `status` needs no keeper key
    assert '"completed": 1' in capsys.readouterr().out