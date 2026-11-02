"""Helpers for DB-backed API tests: SIWE sign-in with Anvil dev keys and ORM seeding."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from eth_account import Account
from eth_account.messages import encode_defunct
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.auth.siwe import build_message
from app.core.ids import agreement_uuid, dispute_uuid, milestone_uuid
from app.db.models import (
    Agreement,
    ChainEvent,
    Dispute,
    JurorDraw,
    Milestone,
    MilestoneSubmission,
    User,
    VotingRound,
)
from tests.conftest import ANVIL_KEYS

ESCROW = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
COURT = "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512"
CHAIN_ID = 31337
DOMAIN = "localhost:5173"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def account(index: int):
    return Account.from_key(ANVIL_KEYS[index])


def address(index: int) -> str:
    return account(index).address


def sign(message: str, index: int) -> str:
    return "0x" + bytes(account(index).sign_message(encode_defunct(text=message)).signature).hex()


@dataclass
class ApiHarness:
    http: httpx.AsyncClient
    factory: async_sessionmaker
    store: Any
    tokens: dict[int, str] = field(default_factory=dict)

    async def siwe_message(self, index: int, **overrides: Any) -> str:
        nonce = (await self.http.get("/api/v1/auth/nonce")).json()["nonce"]
        params = dict(domain=DOMAIN, address=address(index), uri=f"http://{DOMAIN}", chain_id=CHAIN_ID,
                      nonce=nonce, issued_at=datetime.now(timezone.utc),
                      statement="Sign in to Milestone Escrow")
        params.update(overrides)
        return build_message(**params)

    async def login(self, index: int) -> str:
        if index not in self.tokens:
            message = await self.siwe_message(index)
            response = await self.http.post("/api/v1/auth/verify",
                                             json={"message": message, "signature": sign(message, index)})
            assert response.status_code == 200, response.text
            self.tokens[index] = response.json()["access_token"]
        return self.tokens[index]

    async def headers(self, index: int) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self.login(index)}"}

    async def get(self, url: str, as_: int, **kwargs: Any) -> httpx.Response:
        return await self.http.get(url, headers=await self.headers(as_), **kwargs)

    async def post(self, url: str, as_: int, **kwargs: Any) -> httpx.Response:
        return await self.http.post(url, headers=await self.headers(as_), **kwargs)

    # ------------------------------------------------------------------------------------------- seeding
    async def user(self, index: int) -> User:
        from sqlalchemy import select
        from sqlalchemy.dialects.postgresql import insert

        async with self.factory() as session, session.begin():
            await session.execute(insert(User).values(wallet_address=address(index))
                                  .on_conflict_do_nothing(index_elements=[User.wallet_address]))
            return (await session.execute(select(User).where(User.wallet_address == address(index)))).scalar_one()

    async def agreement(self, onchain_id: int = 1, client: int = 0, contractor: int = 1,
                        milestones: list[dict[str, Any]] | None = None, arbitrator: str = COURT) -> Agreement:
        client_user, contractor_user = await self.user(client), await self.user(contractor)
        agreement = Agreement(id=agreement_uuid(CHAIN_ID, ESCROW, onchain_id), chain_id=CHAIN_ID,
                              onchain_agreement_id=onchain_id, client_id=client_user.id,
                              contractor_id=contractor_user.id, arbitrator_address=arbitrator,
                              title=f"Agreement #{onchain_id}", terms_ipfs_hash="",
                              created_at=NOW + timedelta(seconds=onchain_id))
        async with self.factory() as session, session.begin():
            session.add(agreement)
            for spec in milestones if milestones is not None else [{"index": 1, "state": "DEPOSITED"}]:
                index = spec["index"]
                session.add(Milestone(
                    id=milestone_uuid(CHAIN_ID, ESCROW, onchain_id, index), agreement=agreement,
                    milestone_index=index, title=f"Milestone #{index}",
                    amount_wei=spec.get("amount", 10**18), deadline=spec.get("deadline", NOW + timedelta(days=7)),
                    state=spec.get("state", "DEPOSITED"), submission_ipfs_hash=spec.get("cid"),
                ))
        return agreement

    async def submission(self, agreement_onchain_id: int, index: int, submitter: int, cid: str,
                         title: str = "Deliverable") -> None:
        user = await self.user(submitter)
        async with self.factory() as session, session.begin():
            session.add(MilestoneSubmission(
                milestone_id=milestone_uuid(CHAIN_ID, ESCROW, agreement_onchain_id, index), submitter_id=user.id,
                title=title, description="Work product", attachment_cid=cid, original_filename="work.pdf",
                content_type="application/pdf", size_bytes=1234))

    async def dispute(self, agreement_onchain_id: int, index: int, onchain_dispute_id: int = 1,
                      state: str = "COMMIT", current_round: int = 1, jurors: dict[int, int] | None = None,
                      winning_ruling: int | None = None) -> uuid.UUID:
        dispute_id = dispute_uuid(CHAIN_ID, COURT, onchain_dispute_id)
        juror_users = {idx: await self.user(idx) for idx in (jurors or {})}
        async with self.factory() as session, session.begin():
            session.add(Dispute(id=dispute_id, milestone_id=milestone_uuid(CHAIN_ID, ESCROW, agreement_onchain_id, index),
                                chain_id=CHAIN_ID, arbitrator_address=COURT, arbitrator_dispute_id=onchain_dispute_id,
                                current_round=current_round, state=state, winning_ruling=winning_ruling,
                                phase_deadline=NOW + timedelta(hours=1)))
            await session.flush()
            for round_index in range(current_round):
                session.add(VotingRound(dispute_id=dispute_id, round_index=round_index,
                                        drawn_juror_count=sum((jurors or {}).values()),
                                        commit_deadline=NOW + timedelta(hours=1 + round_index),
                                        reveal_deadline=NOW + timedelta(hours=2 + round_index),
                                        appealed=round_index < current_round - 1))
                for idx, votes in (jurors or {}).items():
                    session.add(JurorDraw(dispute_id=dispute_id, round_index=round_index,
                                          juror_id=juror_users[idx].id, drawn_votes=votes))
        return dispute_id

    async def event(self, name: str, block: int, agreement_id=None, milestone_id=None, dispute_id=None,
                    payload: dict | None = None, log_index: int = 0) -> None:
        async with self.factory() as session, session.begin():
            session.add(ChainEvent(chain_id=CHAIN_ID, contract_address=ESCROW, event_name=name, block_number=block,
                                   block_timestamp=NOW + timedelta(seconds=block), tx_hash="0x" + f"{block:064x}",
                                   log_index=log_index, agreement_id=agreement_id, milestone_id=milestone_id,
                                   dispute_id=dispute_id, payload=payload or {}))