"""Full-stack end-to-end: Anvil + indexer + BullMQ keepers + Redis notifications + PostgreSQL + the HTTP API.

One agreement walks the whole M4 feature set with real signatures and real transactions:
SIWE sign-in -> fund two milestones -> deliverable upload (spec endpoint 1) -> on-chain submission -> dispute ->
evidence (spec endpoint 2) -> keepers draw jurors -> juror dashboard (spec endpoint 3) -> commit/reveal ->
keepers advance phases, slash the juror who did not reveal, finalize the ruling -> escrow pays out; meanwhile the
keepers also auto-refund the second milestone, whose deadline passed undelivered.
"""
import asyncio
import contextlib
import time
import httpx
import pytest
from bullmq import Queue, Worker
from eth_account import Account
from eth_utils import keccak
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker
from app.api.deps import get_db
from app.api.realtime import hub
from app.auth.store import MemoryAuthStore, get_auth_store
from app.core.cid import cid_v0_to_bytes32
from app.core.ids import agreement_uuid, milestone_uuid
from app.indexer.worker import EscrowEventIndexer, MemoryCursorStore, RedisPublisher
from app.keepers.processor import KeeperProcessor
from app.keepers.scheduler import KeeperScheduler
from app.keepers.settings import ANVIL_KEEPER_KEY, KeeperSettings
from app.keepers.tx import TxSender
from app.main import app
from app.services.ipfs import mock_cid
from tests.chain.conftest import wait_for
from tests.conftest import apply_schema_sql
from tests.helpers import ApiHarness

pytestmark = pytest.mark.chain

CLIENT, CONTRACTOR, JUROR_A, JUROR_B, STRANGER = 0, 1, 2, 3, 4
ONE_ETH = 10**18
FEE = 10**15
DELIVERABLE = b"%PDF-1.7\nfull-stack deliverable\x00\x01"


@pytest.fixture
async def stack(chain, pg_schema, redis_url, monkeypatch, tmp_path):
    court = await chain.deploy("MockCourt", FEE, 3, 5, 6, 2)
    escrow = await chain.deploy("KeeperTestEscrow")
    await chain.send(court.functions.setJurorPool([chain.address(JUROR_A), chain.address(JUROR_B)], [2, 1]), 0)

    engine, _ = pg_schema
    await apply_schema_sql(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for key, value in {"JWT_SECRET": "e2e-" + "s" * 44, "IPFS_MOCK": "true", "IPFS_CACHE_DIR": str(tmp_path),
                       "INDEXER_WAIT_SECONDS": "10", "REDIS_URL": redis_url}.items():
        monkeypatch.setenv(key, value)

    stop = asyncio.Event()
    publisher = RedisPublisher(redis_url)
    indexer = EscrowEventIndexer(chain.w3, escrow.address, factory, MemoryCursorStore(),
                                 court_addresses=(court.address,), publisher=publisher)
    settings = KeeperSettings(rpc_url=chain.url, escrow_address=escrow.address, redis_url=redis_url,
                              private_key=ANVIL_KEEPER_KEY, court_addresses=(court.address,),
                              queue_name=f"e2e-{time.time_ns()}", grace_seconds=0.3, max_attempts=5, backoff_ms=300)
    queue = Queue(settings.queue_name, {"connection": redis_url})
    cursor_redis = Redis.from_url(redis_url, decode_responses=True)
    scheduler = KeeperScheduler(chain.w3, queue, settings, cursor_redis)
    processor = KeeperProcessor(chain.w3, TxSender(chain.w3, Account.from_key(ANVIL_KEEPER_KEY)),
                                grace_seconds=settings.grace_seconds)
    results: dict[str, dict] = {}
    worker = Worker(settings.queue_name, processor, {"connection": redis_url, "concurrency": 1})
    worker.on("completed", lambda job, result: results.setdefault(job.id, result))

    async def loop(fn, interval):
        while not stop.is_set():
            await fn()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    tasks = [asyncio.create_task(loop(indexer.poll_once, 0.3)), asyncio.create_task(loop(scheduler.poll_once, 0.3))]

    store = MemoryAuthStore()

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_store] = lambda: store
    await hub.ensure_listener()
    subscriptions = {who: hub.subscribe(chain.address(who)) for who in (CLIENT, JUROR_A, STRANGER)}
    inbox = {who: queue for who, (_sub_id, queue) in subscriptions.items()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http:
        yield type("Stack", (), dict(chain=chain, court=court, escrow=escrow, api=ApiHarness(http, factory, store),
                                     results=results, inbox=inbox, queue=queue))
    stop.set()
    await asyncio.gather(*tasks)
    await worker.close()
    await queue.close()
    await cursor_redis.aclose()
    await publisher.close()
    for sub_id, _queue in subscriptions.values():
        hub.unsubscribe(sub_id)
    await hub.close()
    app.dependency_overrides.clear()


async def _json(api: ApiHarness, url: str, as_: int):
    response = await api.get(url, as_=as_)
    assert response.status_code == 200, (url, response.status_code, response.text)
    return response.json()


def _drain(queue) -> list[dict]:
    messages = []
    while not queue.empty():
        messages.append(queue.get_nowait())
    return messages


async def test_full_dispute_lifecycle_across_every_backend_component(stack):
    s, chain, api = stack, stack.chain, stack.api
    for who in (CLIENT, CONTRACTOR, JUROR_A, JUROR_B, STRANGER):
        await api.login(who)  # real EIP-4361 messages signed with the Anvil keys

    # ---- Client opens the agreement with the court as arbitrator and escrows two milestones.
    await chain.send(s.escrow.functions.createAgreement(chain.address(CONTRACTOR), s.court.address, b""), CLIENT)
    now = await chain.now()
    await chain.send(s.escrow.functions.fundMilestone(1, 1, now + 900), CLIENT, value=ONE_ETH)
    await chain.send(s.escrow.functions.fundMilestone(1, 2, now + 4), CLIENT, value=ONE_ETH // 2)
    agreement_id = agreement_uuid(31337, s.escrow.address, 1)
    milestone_1 = milestone_uuid(31337, s.escrow.address, 1, 1)

    # ---- Spec endpoint 1: the contractor uploads the deliverable through the API, then anchors it on-chain.
    submit_url = f"/api/v1/agreements/{agreement_id}/milestones/{milestone_1}/submit"
    form = {"submission_title": "Dashboard v1", "deliverable_description": "Responsive dashboard + wallet login"}
    files = {"file": ("dashboard.pdf", DELIVERABLE, "application/pdf")}
    assert (await api.post(submit_url, as_=CLIENT, data=form, files=files)).status_code == 403
    uploaded = await api.post(submit_url, as_=CONTRACTOR, data=form, files=files)
    assert uploaded.status_code == 201, uploaded.text
    cid = uploaded.json()["ipfs_metadata_url"].removeprefix("ipfs://")
    assert cid == mock_cid(DELIVERABLE)
    await chain.send(s.escrow.functions.submitMilestone(1, 1, cid_v0_to_bytes32(cid)), CONTRACTOR)
    contractor_before = await chain.balance(CONTRACTOR)  # the contractor sends no more transactions

    async def milestone_state(index, expected):
        detail = await _json(api, f"/api/v1/agreements/{agreement_id}", CLIENT)
        milestone = next(m for m in detail["milestones"] if m["milestone_index"] == index)
        return detail if milestone["state"] == expected else None

    detail = await wait_for(lambda: milestone_state(1, "SUBMITTED"), message="indexed submission")
    (deliverable,) = detail["milestones"][0]["deliverables"]
    assert deliverable["anchored_on_chain"] is True and deliverable["attachment_cid"] == cid
    assert [e["event"] for e in detail["milestones"][0]["timeline"]] == ["MilestoneFunded", "MilestoneSubmitted"]

    # ---- The client disputes the deliverable on-chain (pays the arbitration fee).
    await chain.send(s.escrow.functions.raiseDispute(1, 1), CLIENT, value=FEE)

    async def dispute_listed():
        listed = await _json(api, "/api/v1/disputes", CLIENT)
        return listed["items"][0] if listed["items"] else None

    dispute = await wait_for(dispute_listed, message="indexed dispute")
    dispute_url = f"/api/v1/disputes/{dispute['id']}"
    assert dispute["arbitrator_dispute_id"] == 1 and dispute["viewer_role"] == "client"
    assert (await api.get(dispute_url, as_=STRANGER)).status_code == 403

    # ---- Spec endpoint 2: both parties file evidence (file pinned first through /ipfs/upload).
    for who, title in ((CLIENT, "Missing features"), (CONTRACTOR, "Acceptance checklist")):
        pinned = await api.post("/api/v1/ipfs/upload", as_=who, files={"file": (f"{who}.txt", title.encode(), "text/plain")})
        evidence = await api.post(f"{dispute_url}/evidence", as_=who, json={
            "evidence_title": title, "evidence_summary": f"{title}: see attached file", "file_cid": pinned.json()["cid"]})
        assert evidence.status_code == 200, evidence.text
        assert evidence.json()["erc1497_evidence_url"].startswith("ipfs://")
    assert (await api.post(f"{dispute_url}/evidence", as_=JUROR_A, json={
        "evidence_title": "x", "evidence_summary": "y", "file_cid": cid})).status_code == 403

    # ---- Keepers end the evidence period: jurors are drawn. Spec endpoint 3 shows the juror's assignment.
    async def drawn(who, phase):
        board = await _json(api, f"/api/v1/juror/{chain.address(who)}/disputes", who)
        active = board["active_drawn_disputes"]
        return active[0] if active and active[0]["current_phase"] == phase else None

    assignment = await wait_for(lambda: drawn(JUROR_A, "COMMIT"), timeout=30, message="juror draw")
    assert (assignment["dispute_id"], assignment["drawn_votes_count"]) == (1, 2)
    assert assignment["court_name"] == "General Court" and assignment["has_committed"] is False
    juror_view = await _json(api, f"/api/v1/agreements/{agreement_id}", JUROR_A)
    assert juror_view["role"] == "juror"  # jurors may read the deliverable they judge
    assert len(await _json(api, f"{dispute_url}/evidence", JUROR_A)) == 2

    salt = keccak(text="juror-a-secret")
    await chain.send(s.court.functions.commitVote(1, keccak((2).to_bytes(32, "big") + salt)), JUROR_A)
    await chain.send(s.court.functions.commitVote(1, keccak(text="b never reveals")), JUROR_B)
    await wait_for(lambda: drawn(JUROR_A, "REVEAL"), timeout=30, message="reveal phase")
    await chain.send(s.court.functions.revealVote(1, 2, salt), JUROR_A)

    # ---- Keepers: reveal -> appeal (+ slash B), appeal window expires -> ruling executed by the escrow.
    async def resolved():
        body = await _json(api, dispute_url, CONTRACTOR)
        return body if body["state"] == "RESOLVED" else None

    final = await wait_for(resolved, timeout=45, message="resolution")
    assert final["winning_ruling"] == 2
    (round0,) = final["rounds"]
    jurors = {j["juror"]: j for j in round0["jurors"]}
    assert jurors[chain.address(JUROR_A)]["vote_choice"] == 2 and jurors[chain.address(JUROR_A)]["revealed"]
    assert jurors[chain.address(JUROR_B)]["slashed_amount"] == str(ONE_ETH)  # 1 vote x 1 ether (MockCourt)
    assert (round0["votes_committed"], round0["votes_revealed"]) == (3, 2)
    timeline = [e["event"] for e in final["timeline"]]
    assert {"DisputeRaised", "JurorDrawn", "RoundStarted", "VoteRevealed", "JurorSlashed", "RulingExecuted"} <= set(timeline)
    assert await chain.balance(CONTRACTOR) - contractor_before == ONE_ETH  # ruling 2: the escrow paid the contractor
    await wait_for(lambda: milestone_state(1, "RESOLVED"), message="milestone resolved")

    # ---- Meanwhile the keepers refunded milestone 2 (deadline passed, nothing delivered).
    detail = await wait_for(lambda: milestone_state(2, "REFUNDED"), timeout=30, message="default settlement")
    assert detail["status"] == "COMPLETED"
    refund_events = [e for e in detail["milestones"][1]["timeline"] if e["event"] == "MilestoneRefunded"]
    assert refund_events and refund_events[0]["data"]["amount"] == str(ONE_ETH // 2)  # > 2^53: string

    # ---- History, closed evidence, keeper outcomes, live notifications.
    board = await _json(api, f"/api/v1/juror/{chain.address(JUROR_A)}/disputes", JUROR_A)
    assert board["active_drawn_disputes"] == [] and board["past_disputes"][0]["current_phase"] == "RESOLVED"
    closed = await api.post(f"{dispute_url}/evidence", as_=CLIENT, json={
        "evidence_title": "late", "evidence_summary": "late", "file_cid": cid})
    assert closed.status_code == 409

    executed = [r for r in s.results.values() if r["status"] == "executed"]
    assert len(executed) >= 5  # draw, commit->reveal, reveal->appeal, slash, appeal->resolved (+ refund)
    assert all(0 < r["seconds_after_deadline"] < 120 for r in executed)  # spec: within 120 s of expiry

    client_events = {m["event"] for m in _drain(s.inbox[CLIENT])}
    juror_events = {m["event"] for m in _drain(s.inbox[JUROR_A])}
    assert {"AgreementCreated", "DisputeRaised", "RulingExecuted", "MilestoneRefunded"} <= client_events
    assert {"JurorDrawn", "VoteRevealed", "RulingExecuted"} <= juror_events
    assert "AgreementCreated" not in juror_events  # jurors were drawn later; earlier agreement events are private
    assert _drain(s.inbox[STRANGER]) == []