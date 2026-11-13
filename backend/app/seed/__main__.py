"""Seed a local Pact stack with demo accounts, listings and order history:  python -m app.seed

Runs once (a marker row makes later runs a no-op). It needs the local Anvil chain with the contracts deployed,
because the history is real: every finished order was funded, delivered and approved through MilestoneEscrow, and
every juror really staked JURY in the courts. The accounts are Anvil's public development wallets, so this is for
local demos only and refuses to run on any other chain.

Env: DATABASE_URL, RPC_URL, ESCROW_CONTRACT_ADDRESS, IPFS_CACHE_DIR (listing covers and sample files live there).
"""
from __future__ import annotations
import asyncio
import io
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Any
import httpx
from sqlalchemy import select, update
from web3 import AsyncHTTPProvider, AsyncWeb3
from web3.logs import DISCARD
from app.api.auth import DEMO_PASSWORD
from app.auth.passwords import hash_password
from app.auth.tokens import issue_access_token
from app.chain.abi import COURT_ABI, ESCROW_ABI, JURY_TOKEN_ABI
from app.core import config
from app.core.cid import cid_v0_to_bytes32
from app.core.ids import agreement_uuid, milestone_uuid
from app.db.models import ChainCursor, Favorite, Notification, Order, Review, Service, User
from app.db.session import get_engine, get_session_factory
from app.indexer.worker import DbCursorStore, EscrowEventIndexer, IndexerSettings, cursor_key
from app.marketplace import courts, taxonomy
from app.seed import data
from app.seed.art import cover_svg
from app.services.ipfs import cache_dir, cache_put, mock_cid

logger = logging.getLogger("pact.seed")
MARKER = "seed:v1"
BATCH_GAS = 600_000
LOCAL_CHAIN_ID = 31337
DAY = 86400


# ----------------------------------------------------------------------------------------------- local pins
async def pin_json_local(json_data, *, name=None, client=None) -> str:
    encoded = json.dumps(json_data, sort_keys=True).encode()
    cid = mock_cid(encoded)
    cache_put(cid, encoded, "application/json", f"{cid}.json")
    return cid


async def pin_file_local(file, metadata=None, *, name=None, client=None) -> str:
    content = await file.read()
    cid = mock_cid(content)
    cache_put(cid, content, file.content_type, file.filename)
    return cid


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def pin_bytes(content: bytes, content_type: str, filename: str) -> str:
    cid = mock_cid(content)
    cache_put(cid, content, content_type, filename)
    return cid


# ---------------------------------------------------------------------------------------------------- chain
class Chain:
    def __init__(self, w3: AsyncWeb3, accounts: list[str]) -> None:
        self.w3 = w3
        self.accounts = accounts
        self.escrow = w3.eth.contract(address=AsyncWeb3.to_checksum_address(config.escrow_address()), abi=ESCROW_ABI)
        self.token = w3.eth.contract(address=AsyncWeb3.to_checksum_address(config.jury_token_address()),
                                     abi=JURY_TOKEN_ABI)

    async def send(self, fn, sender: str, value: int = 0) -> Any:
        tx_hash = await fn.transact({"from": sender, "value": value})
        receipt = await self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60, poll_latency=0.05)
        if receipt["status"] != 1:
            raise RuntimeError(f"Seed transaction reverted: {fn.fn_name}")
        return receipt

    async def batch(self, calls: list[tuple[Any, str, int]]) -> list[Any]:
        """Send many transactions and mine them together.

        One block per transaction would push the chain's clock ahead of real time (recent Anvil versions give
        every block a later timestamp than its parent, so hundreds of blocks mined within seconds end up minutes
        in the future), and every deadline on the chain would then run late by that much.
        """
        await self.w3.provider.make_request("evm_setAutomine", [False])
        try:
            # Explicit gas: later calls depend on earlier ones that are still pending, so they cannot be estimated.
            hashes = [await fn.transact({"from": sender, "value": value, "gas": BATCH_GAS})
                      for fn, sender, value in calls]
            receipts: dict[int, Any] = {}
            for _ in range(len(calls) + 5):  # a block holds ~50 of these; mine until all are in
                await self.w3.provider.make_request("evm_mine", [])
                for index, tx_hash in enumerate(hashes):
                    if index not in receipts:
                        try:
                            receipts[index] = await self.w3.eth.get_transaction_receipt(tx_hash)
                        except Exception:
                            pass
                if len(receipts) == len(hashes):
                    break
            else:
                raise RuntimeError("Seed transactions were not mined")
        finally:
            await self.w3.provider.make_request("evm_setAutomine", [True])
        for index, (fn, _sender, _value) in enumerate(calls):
            if receipts[index]["status"] != 1:
                raise RuntimeError(f"Seed transaction reverted: {fn.fn_name}")
        return [receipts[i] for i in range(len(calls))]

    async def now(self) -> int:
        return int((await self.w3.eth.get_block("latest"))["timestamp"])


class Seeder:
    def __init__(self, chain: Chain, http: httpx.AsyncClient, factory, indexer: EscrowEventIndexer) -> None:
        self.chain = chain
        self.http = http
        self.factory = factory
        self.indexer = indexer
        self.users: dict[str, User] = {}
        self.tokens: dict[str, str] = {}
        self.services: dict[str, Service] = {}
        self.chain_id = LOCAL_CHAIN_ID

    # ------------------------------------------------------------------------------------------- accounts
    async def create_users(self) -> None:
        password_hash = hash_password(DEMO_PASSWORD)
        now = datetime.now(timezone.utc)
        async with self.factory() as session, session.begin():
            for persona in data.PERSONAS:
                wallet = self.chain.accounts[persona.index]
                user = (await session.execute(select(User).where(User.wallet_address == wallet))).scalar_one_or_none()
                if user is None:
                    user = User(wallet_address=wallet)
                    session.add(user)
                user.username, user.display_name = persona.username, persona.name
                user.email = f"{persona.username}@pact.example"
                user.headline, user.bio, user.country = persona.headline, persona.bio, persona.country
                user.skills = list(persona.skills)
                user.languages = [{"language": lang, "level": level} for lang, level in persona.languages]
                user.education = [{"school": s, "degree": d, "year": y} for s, d, y in persona.education]
                user.certifications = [{"name": n, "issuer": i, "year": y} for n, i, y in persona.certifications]
                user.is_seller, user.is_demo, user.demo_role = persona.role == "seller", True, persona.role
                user.password_hash = password_hash
                user.created_at = now - timedelta(days=persona.member_days)
                user.onboarded_at = user.created_at
                user.last_seen_at = now - timedelta(minutes=(persona.index * 7) % 240)
                self.users[persona.username] = user
        for username, user in self.users.items():
            self.tokens[username], _ = issue_access_token(user.wallet_address, user.id, self.chain_id)
        logger.info("Created %d demo accounts (password for all: %s)", len(self.users), DEMO_PASSWORD)

    def auth(self, username: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[username]}"}

    async def api(self, method: str, url: str, as_: str, **kwargs: Any) -> Any:
        response = await self.http.request(method, url, headers=self.auth(as_), **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Seed call {method} {url} as {as_} failed: {response.status_code} {response.text}")
        return response.json() if response.content else None

    # ------------------------------------------------------------------------------------------- listings
    async def create_listings(self) -> None:
        now = datetime.now(timezone.utc)
        async with self.factory() as session, session.begin():
            for number, listing in enumerate(data.LISTINGS):
                seller = self.users[listing.seller]
                label = taxonomy.subcategory_name(listing.category, listing.subcategory) or ""
                cover = pin_bytes(cover_svg(_sentence(listing.title.removeprefix("I will ")), listing.category,
                                            label, number), "image/svg+xml", f"{listing.key}.svg")
                tiers = ("basic", "standard", "premium")
                packages = [{"tier": tiers[i], "name": name, "description": description, "price_wei": data.wei(eth),
                             "delivery_days": days, "revisions": revisions, "features": list(features)}
                            for i, (name, description, eth, days, revisions, features) in enumerate(listing.packages)]
                service = Service(
                    seller_id=seller.id, title=listing.title, category_slug=listing.category,
                    subcategory_slug=listing.subcategory, description=listing.description, tags=list(listing.tags),
                    images=[cover], packages=packages,
                    faqs=[{"question": q, "answer": a} for q, a in listing.faqs],
                    requirements=listing.requirements, status="ACTIVE",
                    min_price_wei=min(int(p["price_wei"]) for p in packages),
                    min_delivery_days=min(p["delivery_days"] for p in packages),
                    created_at=now - timedelta(days=120 - number * 3), updated_at=now,
                )
                session.add(service)
                self.services[listing.key] = service
        logger.info("Published %d listings", len(self.services))

    # --------------------------------------------------------------------------------------------- jurors
    async def stake_jurors(self) -> None:
        deployer = self.chain.accounts[0]
        court_list = courts.courts()
        calls: list[tuple[Any, str, int]] = []
        for number, persona in enumerate(data.JURORS):
            juror = self.chain.accounts[persona.index]
            calls.append((self.chain.token.functions.transfer(juror, 5_000 * 10**18), deployer, 0))
            for position, court in enumerate(court_list):
                amount = (300 + 100 * ((number + position * 2) % 6)) * 10**18
                contract = self.chain.w3.eth.contract(address=court.address, abi=COURT_ABI)
                calls.append((self.chain.token.functions.approve(court.address, amount), juror, 0))
                calls.append((contract.functions.stake(amount), juror, 0))
        await self.chain.batch(calls)
        logger.info("%d jurors staked JURY in %d courts", len(data.JURORS), len(court_list))

    # --------------------------------------------------------------------------------------------- orders
    async def index(self) -> None:
        await self.indexer.poll_once()

    async def fund_call(self, order: dict[str, Any], position: int) -> tuple[Any, str, int]:
        """The transaction with which the client funds a milestone."""
        item = next(m for m in order["milestones"] if m["position"] == position)
        client = order["client"]["wallet_address"]
        deadline = await self.chain.now() + item["delivery_days"] * DAY
        amount = int(item["amount_wei"])
        if order["agreement"] is None:
            return (self.chain.escrow.functions.openOrder(
                order["contractor"]["wallet_address"], order["arbitrator_address"], b"",
                bytes.fromhex(order["order_ref"][2:]), order["meta_evidence_uri"] or "", deadline), client, amount)
        agreement_id = order["agreement"]["onchain_agreement_id"]
        return (self.chain.escrow.functions.fundMilestone(agreement_id, position, deadline), client, amount)

    def agreement_id(self, receipt: Any) -> int:
        """On-chain id of the agreement an openOrder transaction created."""
        events = self.chain.escrow.events.AgreementCreated().process_receipt(receipt, errors=DISCARD)
        return int(events[0]["args"]["agreementId"])

    async def fund(self, order: dict[str, Any], position: int) -> int:
        """Client funds a milestone. Returns the on-chain agreement id."""
        receipt = await self.chain.send(*await self.fund_call(order, position))
        return self.agreement_id(receipt) if order["agreement"] is None else order["agreement"]["onchain_agreement_id"]

    async def deliver(self, order: dict[str, Any], agreement_id: int, position: int, title: str, note: str) -> None:
        await self.chain.send(*await self.delivery_call(order, agreement_id, position, title, note))

    async def delivery_call(self, order: dict[str, Any], agreement_id: int, position: int, title: str,
                            note: str) -> tuple[Any, str, int]:
        """Upload the deliverable through the API and return the transaction that anchors it."""
        contractor_name = order["contractor"]["username"]
        escrow = self.chain.escrow.address
        url = (f"/api/v1/agreements/{agreement_uuid(self.chain_id, escrow, agreement_id)}/milestones/"
               f"{milestone_uuid(self.chain_id, escrow, agreement_id, position)}/submit")
        body = (f"Pact demo delivery\n\nOrder #{order['order_number']}: {order['title']}\n"
                f"Milestone {position}: {title}\n\n{note}\n").encode()
        submitted = await self.api("POST", url, contractor_name,
                                   data={"submission_title": title, "deliverable_description": note},
                                   files={"file": (f"delivery-{order['order_number']}-{position}.txt",
                                                   io.BytesIO(body), "text/plain")})
        cid = submitted["ipfs_metadata_url"].removeprefix("ipfs://")
        return (self.chain.escrow.functions.submitMilestone(agreement_id, position, cid_v0_to_bytes32(cid)),
                order["contractor"]["wallet_address"], 0)

    async def approve(self, order: dict[str, Any], agreement_id: int, position: int) -> None:
        await self.chain.send(self.chain.escrow.functions.approveMilestone(agreement_id, position),
                              order["client"]["wallet_address"])

    async def refresh(self, order: dict[str, Any], as_: str | None = None) -> dict[str, Any]:
        return await self.api("GET", f"/api/v1/orders/{order['id']}", as_ or order["client"]["username"])

    async def history(self) -> None:
        """Finished orders, so listings and profiles have ratings backed by real escrow history."""
        accepted: list[tuple[data.PastOrder, dict[str, Any]]] = []
        for past in data.PAST_ORDERS:
            service = self.services[past.listing]
            seller = next(l.seller for l in data.LISTINGS if l.key == past.listing)
            order = await self.api("POST", "/api/v1/orders", past.client, json={
                "service_id": str(service.id), "package_tier": past.tier, "requirements": past.requirements})
            order = await self.api("POST", f"/api/v1/orders/{order['id']}/accept", seller)
            accepted.append((past, order))
        receipts = await self.chain.batch([await self.fund_call(order, 1) for _past, order in accepted])
        started = [(past, order, self.agreement_id(receipt)) for (past, order), receipt in zip(accepted, receipts)]
        await self.index()
        await self.chain.batch([
            await self.delivery_call(order, agreement_id, 1, "Final delivery",
                                     "Everything from the package is included. Thank you for the clear brief!")
            for _past, order, agreement_id in started])
        await self.chain.batch([
            (self.chain.escrow.functions.approveMilestone(agreement_id, 1), order["client"]["wallet_address"], 0)
            for _past, order, agreement_id in started])
        await self.index()
        now = datetime.now(timezone.utc)
        for past, order, _agreement_id in started:
            seller = order["contractor"]["username"]
            await self.api("POST", f"/api/v1/orders/{order['id']}/reviews", past.client,
                           json={"rating": past.rating, "comment": past.review})
            await self.api("POST", f"/api/v1/orders/{order['id']}/reviews", seller,
                           json={"rating": past.reply_rating, "comment": past.reply})
        # Spread the history over the past weeks (the chain events themselves all happened just now).
        async with self.factory() as session, session.begin():
            for past, order, _agreement_id in started:
                finished = now - timedelta(days=past.days_ago)
                await session.execute(update(Order).where(Order.id == order["id"]).values(
                    created_at=finished - timedelta(days=6), accepted_at=finished - timedelta(days=5),
                    started_at=finished - timedelta(days=5), completed_at=finished, closed_at=finished))
                await session.execute(update(Review).where(Review.order_id == order["id"]).values(
                    created_at=finished + timedelta(hours=3)))
        logger.info("Completed %d past orders with reviews", len(started))

    async def live_orders(self) -> None:
        """Orders left in different states, so every screen has something to act on."""
        split = [
            {"title": "Design review and clickable prototype", "amount_wei": data.wei(0.2), "delivery_days": 5,
             "description": "Wireframes for all eight screens and a clickable prototype to sign off."},
            {"title": "Core features", "amount_wei": data.wei(0.4), "delivery_days": 12,
             "description": "Accounts, the transactions list, CSV import and the monthly summary."},
            {"title": "Polish, tests and handover", "amount_wei": data.wei(0.2), "delivery_days": 5,
             "description": "Accessibility pass, test suite, CI and a handover document."},
        ]
        # A. Three milestones: first approved, second in progress, third agreed and waiting for funding.
        a = await self.api("POST", "/api/v1/orders", "maya_chen", json={
            "service_id": str(self.services["webapp"].id), "package_tier": "standard", "milestones": split,
            "requirements": "A budgeting dashboard for our pilot customers. Spec and wireframes are in the brief; "
                            "we would like to review the design before any code is written."})
        a = await self.api("POST", f"/api/v1/orders/{a['id']}/accept", "kofi_mensah")
        a_id = await self.fund(a, 1)
        # B. Delivered and waiting for the client's review (approve, ask for a revision, or dispute).
        b = await self.api("POST", "/api/v1/orders", "daniel_okafor", json={
            "service_id": str(self.services["cover"].id), "package_tier": "basic",
            "requirements": "Cover for my cozy farming game's art book: a sunrise over terraced fields, "
                            "with room at the top for the title."})
        b = await self.api("POST", f"/api/v1/orders/{b['id']}/accept", "hana_sato")
        b_id = await self.fund(b, 1)
        await self.index()
        a = await self.refresh(a)
        await self.deliver(a, a_id, 1, "Prototype and wireframes",
                           "Figma prototype link and exported wireframes for all eight screens.")
        await self.approve(a, a_id, 1)
        await self.fund(a, 2)
        b = await self.refresh(b)
        await self.deliver(b, b_id, 1, "Cover illustration, first version",
                           "Front cover at e-book size. The title area is the upper third.")
        await self.index()
        # C. A request the seller has not answered yet.
        await self.api("POST", "/api/v1/orders", "maya_chen", json={
            "service_id": str(self.services["videoedit"].id), "package_tier": "premium",
            "requirements": "An 18-minute product walkthrough for our launch, plus three vertical clips."})
        # D. A custom offer the client has not answered yet.
        await self.api("POST", "/api/v1/orders/offers", "arjun_rao", json={
            "client": "daniel_okafor", "title": "Escrow contract for in-game item trades",
            "description": "As discussed: a small escrow for player-to-player trades with a Foundry test suite, "
                           "delivered in two steps so you can review the design first.",
            "service_id": str(self.services["contract"].id),
            "milestones": [
                {"title": "Design note and interface", "amount_wei": data.wei(0.15), "delivery_days": 4,
                 "description": "Written design, threat model and the Solidity interface."},
                {"title": "Implementation and tests", "amount_wei": data.wei(0.45), "delivery_days": 9,
                 "description": "Contracts, unit and fuzz tests, deployment script."}]})
        # E. Accepted and waiting for the client to fund the first milestone.
        e = await self.api("POST", "/api/v1/orders", "maya_chen", json={
            "service_id": str(self.services["copy"].id), "package_tier": "premium",
            "requirements": "New landing and pricing pages for the budgeting product, plus launch emails."})
        await self.api("POST", f"/api/v1/orders/{e['id']}/accept", "tomas_novak")

        # A little conversation, so the inbox is not empty.
        a = await self.refresh(a)
        for sender, text in (
            ("maya_chen", "The prototype looks great. Approved the first milestone and funded the second."),
            ("kofi_mensah", "Thanks Maya! I will share a staging link at the end of the week."),
            ("maya_chen", "Perfect. Could the CSV import also accept semicolon-separated files?"),
            ("kofi_mensah", "Yes, I will detect the delimiter automatically."),
        ):
            await self.api("POST", f"/api/v1/conversations/{a['conversation_id']}/messages", sender,
                           json={"body": text})
        thread = await self.api("POST", "/api/v1/conversations", "daniel_okafor", json={
            "recipient": "sofia_marin", "service_id": str(self.services["videoedit"].id),
            "message": {"body": "Hi Sofía, do you also edit gameplay trailers? I have about 40 minutes of footage."}})
        await self.api("POST", f"/api/v1/conversations/{thread['id']}/messages", "sofia_marin", json={
            "body": "Hi Daniel! Yes. For a trailer I would suggest a custom offer with two milestones: "
                    "a rough cut first, then the final grade and sound."})
        async with self.factory() as session, session.begin():
            for key in ("logo", "contract", "voice", "agent"):
                session.add(Favorite(user_id=self.users["maya_chen"].id, service_id=self.services[key].id))
            for key in ("character", "videoedit"):
                session.add(Favorite(user_id=self.users["daniel_okafor"].id, service_id=self.services[key].id))
        logger.info("Created the in-progress demo orders and conversations")


async def _contracts_deployed(w3: AsyncWeb3) -> bool:
    """Wait (up to SEED_WAIT_SECONDS) for the node to answer and for the escrow contract to exist."""
    deadline = asyncio.get_running_loop().time() + config.env_float("SEED_WAIT_SECONDS", 240.0)
    address = AsyncWeb3.to_checksum_address(config.escrow_address())
    while True:
        try:
            if len(await w3.eth.get_code(address)) > 1:
                return True
        except Exception:
            pass
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(1)


async def seed() -> int:
    database_url = config.env_str("DATABASE_URL")
    if not database_url:
        logger.error("DATABASE_URL is not set")
        return 2
    factory = get_session_factory(database_url)
    async with factory() as session:
        if (await session.execute(select(ChainCursor).where(ChainCursor.name == MARKER))).scalar_one_or_none():
            logger.info("Demo data is already there; nothing to do")
            return 0
        if (await session.execute(select(User.id).where(User.is_demo.is_(True)).limit(1))).scalar_one_or_none():
            logger.error("A previous seeding run did not finish. Reset the stack (docker compose down -v) and retry.")
            return 1

    w3 = AsyncWeb3(AsyncHTTPProvider(config.rpc_url(), request_kwargs={"timeout": 60}))
    await _contracts_deployed(w3)  # also waits for the node itself
    chain_id = await w3.eth.chain_id
    if chain_id != LOCAL_CHAIN_ID:
        logger.error("Refusing to seed chain %s: demo data is only for a local Anvil chain (31337)", chain_id)
        return 1
    accounts = [AsyncWeb3.to_checksum_address(a) for a in await w3.eth.accounts]
    needed = max(p.index for p in data.PERSONAS) + 1
    if len(accounts) < needed:
        logger.error("The node exposes %d accounts but the demo needs %d: start anvil with --accounts 40",
                     len(accounts), needed)
        return 1
    if not await _contracts_deployed(w3):
        logger.error("No contract at %s: deploy the contracts first", config.escrow_address())
        return 1
    if cache_dir() is None:
        logger.warning("IPFS_CACHE_DIR is not set: listing covers and sample deliveries will not be viewable")

    from app.api.orders import get_meta_pinner
    from app.api.routes import get_ipfs_pinner
    from app.main import app

    app.dependency_overrides[get_meta_pinner] = lambda: pin_json_local
    app.dependency_overrides[get_ipfs_pinner] = lambda: pin_file_local
    settings = IndexerSettings.from_env()
    indexer = EscrowEventIndexer(
        w3, settings.contract_address, factory, DbCursorStore(factory, cursor_key(chain_id, settings)),
        start_block=settings.start_block, batch_size=settings.batch_size, court_addresses=settings.court_addresses)
    started = datetime.now(timezone.utc)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://seed",
                                     timeout=60) as http:
            seeder = Seeder(Chain(w3, accounts), http, factory, indexer)
            await seeder.create_users()
            await seeder.create_listings()
            await seeder.stake_jurors()
            await seeder.index()
            await seeder.history()
            live_from = datetime.now(timezone.utc)
            await seeder.live_orders()
            await seeder.index()
        async with factory() as session, session.begin():
            # History should not flood the bell: only the in-progress orders leave unread notifications.
            await session.execute(update(Notification).where(Notification.created_at < live_from,
                                                             Notification.read_at.is_(None))
                                  .values(read_at=live_from))
            session.add(ChainCursor(name=MARKER, block_number=await w3.eth.block_number))
        latest = await w3.eth.get_block("latest")
        logger.info("Chain is at block %d, its clock %+.0fs from real time", latest["number"],
                    latest["timestamp"] - datetime.now(timezone.utc).timestamp())
    finally:
        app.dependency_overrides.pop(get_meta_pinner, None)
        app.dependency_overrides.pop(get_ipfs_pinner, None)
        await get_engine(database_url).dispose()
    logger.info("Seeding finished in %.1fs", (datetime.now(timezone.utc) - started).total_seconds())
    return 0


def main() -> None:
    logging.basicConfig(level=config.env_str("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("escrow.indexer").setLevel(logging.WARNING)
    sys.exit(asyncio.run(seed()))


if __name__ == "__main__":
    main()
