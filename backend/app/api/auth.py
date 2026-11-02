"""Sign-In with Ethereum: GET /auth/nonce -> wallet signs the EIP-4361 message -> POST /auth/verify -> JWT."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from app.api.deps import CurrentPrincipal, DbSession
from app.auth.siwe import SiweError, verify_message
from app.auth.store import AuthStore, get_auth_store, new_nonce
from app.auth.tokens import issue_access_token
from app.core.config import env_int, env_int_list, env_list
from app.db.models import User

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

DEFAULT_SIWE_DOMAINS = "localhost:5173,127.0.0.1:5173"
DEFAULT_SIWE_CHAIN_IDS = "31337,421614,42161"  # Anvil, Arbitrum Sepolia, Arbitrum One


class NonceResponse(BaseModel):
    nonce: str
    issued_at: datetime
    expires_at: datetime


class VerifyRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4096, description="EIP-4361 message the wallet signed")
    signature: str = Field(min_length=132, max_length=132, description="0x-prefixed 65-byte personal_sign signature")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    address: str
    user_id: str
    chain_id: int


@router.get("/nonce", response_model=NonceResponse, summary="Issue a single-use SIWE nonce")
async def issue_nonce(store: Annotated[AuthStore, Depends(get_auth_store)]) -> NonceResponse:
    ttl = env_int("SIWE_NONCE_TTL_SECONDS", 300)
    nonce = new_nonce()
    await store.put_nonce(nonce, ttl)
    now = datetime.now(timezone.utc)
    return NonceResponse(nonce=nonce, issued_at=now, expires_at=now + timedelta(seconds=ttl))


@router.post("/verify", response_model=TokenResponse, summary="Verify a signed SIWE message and issue a JWT")
async def verify(
    body: VerifyRequest,
    db: DbSession,
    store: Annotated[AuthStore, Depends(get_auth_store)],
) -> TokenResponse:
    try:
        message = verify_message(
            body.message,
            body.signature,
            allowed_domains=env_list("SIWE_DOMAINS", DEFAULT_SIWE_DOMAINS),
            allowed_chain_ids=env_int_list("SIWE_CHAIN_IDS", DEFAULT_SIWE_CHAIN_IDS),
            max_age=timedelta(seconds=env_int("SIWE_MAX_AGE_SECONDS", 600)),
        )
    except SiweError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Sign-in failed: {exc}") from exc

    # Consumed only after the signature checks out, so a forged request cannot burn someone else's nonce.
    if not await store.consume_nonce(message.nonce):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign-in failed: nonce is unknown, expired or already used")

    await db.execute(
        insert(User).values(wallet_address=message.address).on_conflict_do_nothing(index_elements=[User.wallet_address])
    )
    user = (await db.execute(select(User).where(User.wallet_address == message.address))).scalar_one()
    await db.commit()

    token, principal = issue_access_token(message.address, user.id, message.chain_id)
    return TokenResponse(access_token=token, expires_at=principal.expires_at, address=principal.address,
                         user_id=str(user.id), chain_id=principal.chain_id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current access token")
async def logout(principal: CurrentPrincipal, store: Annotated[AuthStore, Depends(get_auth_store)]) -> Response:
    await store.revoke(principal.jti, int(principal.expires_at.timestamp()))
    return Response(status_code=status.HTTP_204_NO_CONTENT)