"""Full-stack end-to-end: Anvil + real contracts + indexer + BullMQ keepers + Redis + PostgreSQL + the HTTP API.

One order walks the whole product with real signatures and real transactions:
SIWE sign-in -> listing -> order request -> accept (meta-evidence pinned) -> openOrder funds milestone 1 and links
the order -> second milestone proposed, agreed and funded -> delivery upload + on-chain submission -> the contractor
disputes -> evidence uploaded and anchored on-chain -> jurors are drawn, commit and reveal -> keepers announce the
phases, slash the silent juror and execute the ruling -> escrow pays out -> the second milestone is auto-refunded
at its deadline -> the order completes and both parties review it. Notifications and chat follow along.
"""
import asyncio
import contextlib
import time
import httpx
import pytest
from bullmq import Queue, Worker
from eth_account import Account
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker
from app.api.deps import get_db
from app.api.realtime import hub
from app.auth.store import MemoryAuthStore, get_auth_store
from app.chain import reader
from app.core.cid import cid_v0_to_bytes32
from app.indexer.worker import DbCursorStore, EscrowEventIndexer, RedisPublisher
from app.keepers.processor import KeeperProcessor
from app.keepers.scheduler import KeeperScheduler
from app.keepers.settings import ANVIL_KEEPER_KEY, KeeperSettings
from app.keepers.tx import TxSender
from app.main import app
from app.services.ipfs import mock_cid
from tests.chain.conftest import FEE, JURORS, STAKE, deploy_system, wait_for
from tests.conftest import apply_schema_sql
from tests.helpers import ApiHarness

pytestmark = pytest.mark.chain

CLIENT, CONTRACTOR, STRANGER = 0, 1, 5
ETH = 10**18
DELIVERABLE = b"%PDF-1.7\nfull-stack deliverable\x00\x01"


@pytest.fixture
async def stack(chain, pg_schema, redis_url, monkeypatch, tmp_path):
    escrow, _token, court = await deploy_system(chain, review_period=600, commit=8, reveal=8, appeal=4)

    engine, _ = pg_schema
    await apply_schema_sql(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for key, value in {"JWT_SECRET": "e2e-" + "s" * 44, "IPFS_MOCK": "true", "IPFS_CACHE_DIR": str(tmp_path),
                       "INDEXER_WAIT_SECONDS": "10", "REDIS_URL": redis_url, "RPC_URL": chain.url,
                       "ESCROW_CONTRACT_ADDRESS": escrow.address,
                       "COURT_ADDRESSES": f"design={court.address}"}.items():
        monkeypatch.setenv(key, value)
    reader.clear_cache()

    stop = asyncio.Event()
    publisher = RedisPublisher(redis_url)
    indexer = EscrowEventIndexer(chain.w3, escrow.address, factory, DbCursorStore(factory, "test-cursor"),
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
    subscriptions = {who: hub.subscribe(chain.address(who)) for who in (CLIENT, JURORS[0], STRANGER)}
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


async def _ok(api: ApiHarness, method: str, url: str, as_: int, **kwargs):
    response = await api.http.request(method, url, headers=await api.headers(as_), **kwargs)
    assert response.status_code < 300, (method, url, response.status_code, response.text)
    return response.json() if response.content else None


async def test_an_order_from_listing_to_ruling_across_every_component(stack):
    s, chain, api = stack, stack.chain, stack.api
    for who in (CLIENT, CONTRACTOR, *JURORS, STRANGER):
        await api.login(who)  # real EIP-4361 messages signed with the Anvil keys

    # ---- The contractor sets up a profile and publishes a listing in a category judged by the design court.
    await _ok(api, "PATCH", "/api/v1/users/me", CONTRACTOR, json={"username": "lena", "display_name": "Lena"})
    listing = await _ok(api, "POST", "/api/v1/services", CONTRACTOR, json={
        "title": "I will design a minimalist logo", "category_slug": "graphics-design",
        "subcategory_slug": "logo-design", "description": "A simple, distinctive mark in vector format.",
        "packages": [{"tier": "basic", "name": "Basic", "price_wei": str(ETH), "delivery_days": 3}]})
    found = await _ok(api, "GET", "/api/v1/services?q=logo", STRANGER)
    assert [i["id"] for i in found["items"]] == [listing["id"]]

    # ---- Request, accept: the terms are pinned as ERC-1497 meta-evidence.
    order = await _ok(api, "POST", "/api/v1/orders", CLIENT, json={
        "service_id": listing["id"], "package_tier": "basic", "requirements": "A logo for a bakery."})
    assert order["status"] == "REQUESTED" and order["court"]["address"] == s.court.address
    order = await _ok(api, "POST", f"/api/v1/orders/{order['id']}/accept", CONTRACTOR)
    assert order["status"] == "ACCEPTED" and order["meta_evidence_uri"].startswith("/ipfs/")
    order_url = f"/api/v1/orders/{order['id']}"

    # ---- The client funds milestone 1 with openOrder; the indexer links the agreement to the order.
    now = await chain.now()
    await chain.send(s.escrow.functions.openOrder(
        chain.address(CONTRACTOR), s.court.address, b"", bytes.fromhex(order["order_ref"][2:]),
        order["meta_evidence_uri"], now + 900), CLIENT, value=ETH)

    async def order_where(check, as_=CLIENT):
        body = await _ok(api, "GET", order_url, as_)
        return body if check(body) else None

    order = await wait_for(lambda: order_where(lambda o: o["status"] == "ACTIVE"), message="order linked")
    assert order["agreement"]["onchain_agreement_id"] == 1 and order["milestones"][0]["state"] == "DEPOSITED"

    # ---- A follow-up milestone under the same agreement: proposed by the contractor, agreed and funded.
    order = await _ok(api, "POST", f"{order_url}/milestones", CONTRACTOR, json={
        "title": "Business card", "amount_wei": str(ETH // 2), "delivery_days": 1})
    second = order["milestones"][1]
    assert second["state"] == "PROPOSED"
    assert (await api.post(f"{order_url}/milestones/{second['id']}/accept", as_=CONTRACTOR)).status_code == 403
    await _ok(api, "POST", f"{order_url}/milestones/{second['id']}/accept", CLIENT)
    await chain.send(s.escrow.functions.fundMilestone(1, 2, await chain.now() + 5), CLIENT, value=ETH // 2)

    # ---- Delivery: upload through the API, then anchor the CID on-chain.
    first = order["milestones"][0]["onchain"]
    submit_url = (f"/api/v1/agreements/{order['agreement']['id']}/milestones/{first['milestone_id']}/submit")
    form = {"submission_title": "Logo v1", "deliverable_description": "Vector files"}
    files = {"file": ("logo.pdf", DELIVERABLE, "application/pdf")}
    assert (await api.post(submit_url, as_=CLIENT, data=form, files=files)).status_code == 403
    uploaded = await api.post(submit_url, as_=CONTRACTOR, data=form, files=files)
    assert uploaded.status_code == 201, uploaded.text
    cid = uploaded.json()["ipfs_metadata_url"].removeprefix("ipfs://")
    assert cid == mock_cid(DELIVERABLE)
    await chain.send(s.escrow.functions.submitMilestone(1, 1, cid_v0_to_bytes32(cid)), CONTRACTOR)
    order = await wait_for(lambda: order_where(lambda o: o["milestones"][0]["state"] == "SUBMITTED"),
                           message="indexed delivery")
    delivered = order["milestones"][0]["onchain"]
    assert delivered["deliverables"][0]["anchored_on_chain"] is True and delivered["settle_at"] is not None
    revision = await _ok(api, "POST", f"{order_url}/revision", CLIENT,
                         json={"milestone_position": 1, "message": "Please try a serif."})
    assert any(e["event"] == "revision_requested" for e in revision["timeline"])

    # ---- The contractor (not only the client) can take it to the court.
    await chain.send(s.escrow.functions.raiseDispute(1, 1), CONTRACTOR, value=FEE)
    contractor_before = await chain.balance(CONTRACTOR)

    async def dispute_listed():
        listed = await _ok(api, "GET", "/api/v1/disputes", CLIENT)
        return listed["items"][0] if listed["items"] else None

    dispute = await wait_for(dispute_listed, message="indexed dispute")
    dispute_url = f"/api/v1/disputes/{dispute['id']}"
    assert dispute["raised_by_role"] == "contractor" and dispute["order_id"] == order["id"]
    assert dispute["court_name"] == "Design & Visual Arts Court"
    assert (await api.get(dispute_url, as_=STRANGER)).status_code == 403
    assert (await _ok(api, "GET", order_url, CLIENT))["effective_status"] == "IN_DISPUTE"

    # ---- Evidence: uploaded through the API, then anchored with MilestoneEscrow.submitEvidence (ERC-1497).
    pinned = await _ok(api, "POST", "/api/v1/ipfs/upload", CLIENT, files={"file": ("brief.txt", b"brief", "text/plain")})
    evidence = await _ok(api, "POST", f"{dispute_url}/evidence", CLIENT, json={
        "evidence_title": "Original brief", "evidence_summary": "Asked for a serif.", "file_cid": pinned["cid"]})
    uri = "/ipfs/" + evidence["erc1497_evidence_url"].removeprefix("ipfs://")
    await chain.send(s.escrow.functions.submitEvidence(1, 1, uri), CLIENT)

    async def anchored():
        rows = await _ok(api, "GET", f"{dispute_url}/evidence", CONTRACTOR)
        return rows if rows and rows[0]["anchored_on_chain"] else None

    await wait_for(anchored, message="anchored evidence")

    # ---- Jurors: drawn at dispute creation; two vote for the contractor, one stays silent.
    voters, silent = JURORS[:2], JURORS[2]

    async def drawn(who, phase):
        board = await _ok(api, "GET", f"/api/v1/juror/{chain.address(who)}/disputes", who)
        active = board["active_drawn_disputes"]
        return active[0] if active and active[0]["phase"] == phase else None

    assignment = await wait_for(lambda: drawn(voters[0], "COMMIT"), message="juror draw")
    assert assignment["order_title"] == "I will design a minimalist logo" and assignment["has_committed"] is False
    case = await _ok(api, "GET", dispute_url, voters[0])
    assert case["viewer_role"] == "juror" and case["order_requirements"] == "A logo for a bakery."
    assert case["deliverables"][0]["attachment_cid"] == cid and case["meta_evidence_cid"]
    assert (await _ok(api, "GET", order_url, voters[0]))["role"] == "juror"
    salts = {j: bytes([j]) * 32 for j in voters}
    for juror in voters:
        commitment = await s.court.functions.hashVote(1, 0, chain.address(juror), 2, salts[juror]).call()
        await chain.send(s.court.functions.commitVote(1, commitment), juror)
    await wait_for(lambda: drawn(voters[0], "REVEAL"), timeout=30, message="reveal phase")
    for juror in voters:
        await chain.send(s.court.functions.revealVote(1, 2, salts[juror]), juror)

    # ---- Keepers: announce APPEAL (slashing the silent juror), then execute the ruling when the window closes.
    async def resolved():
        body = await _ok(api, "GET", dispute_url, CONTRACTOR)
        return body if body["state"] == "RESOLVED" else None

    final = await wait_for(resolved, timeout=60, message="resolution")
    assert final["winning_ruling"] == 2 and final["phase"] == "RESOLVED"
    jurors = {j["juror"]: j for j in final["rounds"][0]["jurors"]}
    assert jurors[chain.address(voters[0])]["vote_choice"] == 2
    assert int(jurors[chain.address(silent)]["slashed_amount"]) > 0
    assert await s.court.functions.stakedBalance(chain.address(silent)).call() < STAKE
    assert await chain.balance(CONTRACTOR) - contractor_before == ETH  # ruling 2: the escrow paid the contractor

    # ---- Meanwhile milestone 2 passed its deadline undelivered: refunded by the keeper. The order completes.
    order = await wait_for(lambda: order_where(lambda o: o["status"] == "COMPLETED"), timeout=45,
                           message="order completion")
    assert [m["state"] for m in order["milestones"]] == ["RESOLVED", "REFUNDED"]
    assert order["totals"]["refunded_wei"] == str(ETH // 2) and order["can_review"] is True
    events = [e["event"] for e in order["timeline"]]
    assert events.index("requested") < events.index("accepted") < events.index("MilestoneFunded")
    assert {"AgreementReference", "Evidence", "DisputeRaised", "RulingExecuted",
            "MilestoneRefunded", "completed"} <= set(events)
    reviewed = await _ok(api, "POST", f"{order_url}/reviews", CLIENT, json={"rating": 4, "comment": "Fair outcome."})
    assert reviewed["can_review"] is False
    assert (await api.post(f"{order_url}/reviews", as_=CLIENT, json={"rating": 5})).status_code == 409
    profile = await _ok(api, "GET", "/api/v1/profiles/lena", STRANGER)
    assert profile["stats"] == {"rating": 4.0, "rating_count": 1, "orders_completed_as_seller": 1,
                                "orders_completed_as_client": 0}

    # ---- Notifications, order chat and live pushes followed every step.
    inbox = await _ok(api, "GET", "/api/v1/notifications", CONTRACTOR)
    types = {n["type"] for n in inbox["items"]}
    assert {"order_requested", "milestone_funded", "revision_requested", "dispute_resolved", "order_completed",
            "review_received"} <= types
    juror_types = {n["type"] for n in (await _ok(api, "GET", "/api/v1/notifications", voters[0]))["items"]}
    assert {"juror_drawn", "juror_reveal", "juror_resolved"} <= juror_types
    assert "juror_slashed" in {n["type"] for n in (await _ok(api, "GET", "/api/v1/notifications", silent))["items"]}
    chat_log = await _ok(api, "GET", f"/api/v1/conversations/{order['conversation_id']}/messages", CLIENT)
    system_lines = [m["body"] for m in chat_log["items"] if m["kind"] == "system"]
    assert any("is funded" in line for line in system_lines) and any("jury ruled" in line for line in system_lines)

    executed = [r for r in s.results.values() if r["status"] == "executed"]
    assert len(executed) >= 4  # announce REVEAL, announce APPEAL, execute ruling, refund
    assert all(0 < r["seconds_after_deadline"] < 120 for r in executed)  # spec: within 120 s of expiry
    client_pushes = _drain(s.inbox[CLIENT])
    assert {"chain_event", "notification", "message", "order_update"} <= {m["type"] for m in client_pushes}
    assert not _drain(s.inbox[STRANGER])  # nothing leaks to an unrelated wallet
    status = await _ok(api, "GET", "/api/v1/chain/status", STRANGER)
    assert status["lag"] == 0 and status["indexed_block"] > 0
