"""BullMQ keepers against a live Anvil chain and the real contracts: scheduling, deadline execution, idempotency."""
import asyncio
import contextlib
import time
from types import SimpleNamespace

import pytest
from bullmq import Queue, Worker
from eth_account import Account
from eth_utils import keccak
from redis.asyncio import Redis

from app.keepers import jobs
from app.keepers.processor import KeeperProcessor
from app.keepers.scheduler import KeeperScheduler
from app.keepers.settings import ANVIL_KEEPER_KEY, KeeperSettings
from app.keepers.tx import TxSender
from tests.chain.conftest import FEE, JURORS, STAKE, deploy_system, wait_for

pytestmark = pytest.mark.chain

CLIENT, CONTRACTOR = 0, 1
ONE_ETH = 10**18
ZERO = "0x" + "00" * 20
DEPOSITED, SUBMITTED, APPROVED, DISPUTED, RESOLVED, REFUNDED = 1, 2, 3, 4, 5, 6


def test_job_ids_are_deterministic_and_colon_free():
    name, data, job_id = jobs.phase_transition(31337, "0xAbC", 7, 0, "COMMIT", 1_800_000_000)
    assert name == jobs.PHASE_TRANSITION and ":" not in job_id
    assert job_id == jobs.phase_transition(31337, "0xabc", 7, 0, "COMMIT", 1_800_000_000)[2]
    assert data == {"chain_id": 31337, "court": "0xAbC", "dispute_id": 7, "round": 0, "phase": "COMMIT",
                    "deadline": 1_800_000_000}
    assert jobs.default_settlement(1, "0xE", 1, 2, 3)[2] != jobs.default_settlement(1, "0xE", 1, 3, 3)[2]
    assert jobs.execute_ruling(1, "0xC", 4, 0, 9)[0] == jobs.EXECUTE_RULING
    assert jobs.slash_unrevealed(1, "0xC", 4, 0, 9)[1]["round"] == 0


def test_settings_validation(monkeypatch):
    for name in ("ESCROW_CONTRACT_ADDRESS", "REDIS_URL", "KEEPER_PRIVATE_KEY", "ARBITRATOR_CONTRACT_ADDRESS",
                 "COURT_ADDRESSES"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="REDIS_URL, KEEPER_PRIVATE_KEY"):
        KeeperSettings.from_env()
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    defaults = KeeperSettings.from_env(require_key=False)
    assert len(defaults.court_addresses) == 5  # every registered court
    assert defaults.escrow_address == "0x5FbDB2315678afecb367f032d93F642f64180aa3"
    monkeypatch.setenv("ARBITRATOR_CONTRACT_ADDRESS", f"{ZERO},0x" + "11" * 20)
    settings = KeeperSettings.from_env(require_key=False)
    assert settings.court_addresses == (ZERO, "0x" + "11" * 20) and settings.queue_name == "escrow-keepers"


@pytest.fixture
async def keepers(chain, redis_url):
    escrow, token, court = await deploy_system(chain)
    settings = KeeperSettings(rpc_url=chain.url, escrow_address=escrow.address, redis_url=redis_url,
                              private_key=ANVIL_KEEPER_KEY, court_addresses=(court.address,),
                              queue_name=f"keepers-{time.time_ns()}", grace_seconds=0.3, max_attempts=6,
                              backoff_ms=300)
    queue = Queue(settings.queue_name, {"connection": redis_url})
    redis = Redis.from_url(redis_url, decode_responses=True)
    scheduler = KeeperScheduler(chain.w3, queue, settings, redis)
    keeper = Account.from_key(ANVIL_KEEPER_KEY)
    processor = KeeperProcessor(chain.w3, TxSender(chain.w3, keeper), grace_seconds=settings.grace_seconds)
    state = SimpleNamespace(chain=chain, court=court, escrow=escrow, token=token, settings=settings, queue=queue,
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
    await k.chain.send(k.escrow.functions.fundMilestone(agreement_id, 1, await k.chain.now() + deadline_in),
                       CLIENT, value=amount)
    return agreement_id


async def _state(k, agreement_id: int, milestone: int = 1) -> int:
    return (await k.escrow.functions.getMilestone(agreement_id, milestone).call())[2]


def _statuses(k, name: str) -> list[str]:
    return [r["status"] for job_id, r in k.results.items() if job_id.startswith(name.replace(":", "_"))]


async def test_undelivered_milestone_is_refunded_at_its_deadline(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=3)
    client_before = await k.chain.balance(CLIENT)
    k.start()
    await wait_for(lambda: _is(k, agreement_id, REFUNDED), message="refund")
    assert await k.chain.balance(CLIENT) - client_before == ONE_ETH  # the keeper paid the gas, not the client
    assert "executed" in _statuses(k, jobs.DEFAULT_SETTLEMENT)


async def _is(k, agreement_id: int, state: int) -> bool:
    return await _state(k, agreement_id) == state


async def test_delivered_milestone_is_released_when_the_review_period_ends(keepers):
    k = keepers
    agreement_id = await _fund(k, deadline_in=600)
    contractor_before = await k.chain.balance(CONTRACTOR)
    await k.chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="work")), CONTRACTOR)
    k.start()
    await wait_for(lambda: _is(k, agreement_id, APPROVED), message="release after the 3 s review period")
    assert await k.chain.balance(CONTRACTOR) > contractor_before + ONE_ETH - 10**16


async def test_extended_deadline_supersedes_the_old_job_and_closed_milestones_are_left_alone(keepers):
    k = keepers
    extended = await _fund(k, deadline_in=3)
    await k.chain.send(k.escrow.functions.extendDeadline(extended, 1, await k.chain.now() + 9), CLIENT)
    approved = await _fund(k, deadline_in=3)
    await k.chain.send(k.escrow.functions.submitMilestone(approved, 1, keccak(text="x")), CONTRACTOR)
    await k.chain.send(k.escrow.functions.approveMilestone(approved, 1), CLIENT)
    k.start()
    await wait_for(lambda: _done(k, "superseded"), message="old job superseded")
    assert await _state(k, extended) == DEPOSITED  # not refunded at the original deadline
    await wait_for(lambda: _is(k, extended, REFUNDED), message="refund at the extended deadline")
    await wait_for(lambda: _done(k, "stale"), message="stale job for the approved milestone")
    assert await _state(k, approved) == APPROVED


async def _done(k, status: str) -> bool:
    return any(r["status"] == status for r in k.results.values())


async def test_keepers_drive_a_dispute_to_its_ruling_and_slash_the_silent_juror(keepers):
    k, chain = keepers, keepers.chain
    agreement_id = await _fund(k, deadline_in=600, arbitrator=k.court.address)
    await chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="work")), CONTRACTOR)
    await chain.send(k.escrow.functions.raiseDispute(agreement_id, 1), CONTRACTOR, value=FEE)  # either party may
    contractor_before = await chain.balance(CONTRACTOR)
    k.start()

    voters, silent = JURORS[:2], JURORS[2]
    salts = {j: keccak(text=f"salt-{j}") for j in voters}
    for juror in voters:  # ruling 2: pay the contractor
        commitment = await k.court.functions.hashVote(1, 0, chain.address(juror), 2, salts[juror]).call()
        await chain.send(k.court.functions.commitVote(1, commitment), juror)

    async def phase(expected: int) -> bool:
        return (await k.court.functions.currentPhase(1).call())[0] == expected

    await wait_for(lambda: phase(2), message="reveal phase")  # COURT_PHASES: 2 = REVEAL
    await asyncio.sleep(1.1)  # the call above may run on the pending block: wait out the deadline's own second
    for juror in voters:
        await chain.send(k.court.functions.revealVote(1, 2, salts[juror]), juror)

    await wait_for(lambda: _is(k, agreement_id, RESOLVED), timeout=45, message="ruling executed by the keeper")
    assert await chain.balance(CONTRACTOR) - contractor_before == ONE_ETH
    assert (await k.court.functions.getDispute(1).call())[4] is True
    assert await k.court.functions.stakedBalance(chain.address(silent)).call() < STAKE  # slashed
    assert await k.court.functions.stakedBalance(chain.address(voters[0])).call() >= STAKE
    assert _statuses(k, jobs.PHASE_TRANSITION).count("executed") == 2  # announced REVEAL, then APPEAL
    assert _statuses(k, jobs.EXECUTE_RULING) == ["executed"]
    assert all(0 < r["seconds_after_deadline"] < 120 for r in k.results.values() if r["status"] == "executed")


async def test_rescans_do_not_duplicate_jobs_and_untrusted_courts_are_ignored(keepers, chain):
    k = keepers
    await _fund(k, deadline_in=600)
    other = await chain.deploy("JurorCourt", k.token.address, FEE, 5, 5, 5)  # not in settings.court_addresses
    for juror in JURORS:
        await chain.send(k.token.functions.transfer(chain.address(juror), STAKE), 0)
        await chain.send(k.token.functions.approve(other.address, STAKE), juror)
        await chain.send(other.functions.stake(STAKE), juror)
    agreement_id = await _fund(k, deadline_in=600, arbitrator=other.address)
    await chain.send(k.escrow.functions.submitMilestone(agreement_id, 1, keccak(text="w")), CONTRACTOR)
    await chain.send(k.escrow.functions.raiseDispute(agreement_id, 1), CLIENT, value=FEE)

    assert await k.scheduler.poll_once() == 2  # the two fundings; nothing for the untrusted court or the disputed delivery
    before = await k.queue.getJobCounts("delayed", "waiting")
    await k.scheduler.rewind()
    await k.scheduler.poll_once()
    assert await k.queue.getJobCounts("delayed", "waiting") == before


async def test_cli_runs_scheduler_and_worker_together_and_reports_status(chain, redis_url, monkeypatch, capsys):
    """The `python -m app.keepers` entry points: both roles in one process, clean shutdown, `status` output."""
    from app.keepers import __main__ as cli

    escrow = await chain.deploy("MilestoneEscrow", 3)
    await chain.send(escrow.functions.createAgreement(chain.address(CONTRACTOR), ZERO, b""), CLIENT)
    await chain.send(escrow.functions.fundMilestone(1, 1, await chain.now() + 2), CLIENT, value=ONE_ETH)
    settings = KeeperSettings(rpc_url=chain.url, escrow_address=escrow.address, redis_url=redis_url,
                              private_key=ANVIL_KEEPER_KEY, queue_name=f"cli-{time.time_ns()}", grace_seconds=0.3,
                              poll_interval=0.2)
    stop = asyncio.Event()
    runner = asyncio.gather(cli.run_scheduler(settings, stop, rescan=True), cli.run_worker(settings, stop))

    async def refunded():
        return (await escrow.functions.getMilestone(1, 1).call())[2] == REFUNDED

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
