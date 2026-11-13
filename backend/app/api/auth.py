"""Authentication.

* Sign-In with Ethereum: GET /auth/nonce -> the wallet signs the EIP-4361 message -> POST /auth/verify -> JWT.
  This is how an account is created: the wallet is the account's identity, because it owns the escrowed funds.
* Password login (optional): an account may set a password and then sign in with its username or email.
  The JWT is the same; on-chain actions still need the account's wallet connected in the browser.
"""
from __future__ import annotations
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from app.api import views
from app.api.deps import CurrentPrincipal, CurrentUser, DbSession
from app.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, hash_password, verify_password
from app.auth.siwe import SiweError, verify_message
from app.auth.store import AuthStore, get_auth_store, new_nonce
from app.auth.tokens import issue_access_token
from app.core.config import chain_id, demo_mode, env_int, env_int_list, env_list
from app.db.models import User

DEMO_PASSWORD = "pactdemo"  # every seeded demo account (python -m app.seed) can also sign in with this password
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

DEFAULT_SIWE_DOMAINS = "localhost:5173,127.0.0.1:5173"
DEFAULT_SIWE_CHAIN_IDS = "31337,421614,42161"  # Anvil, Arbitrum Sepolia, Arbitrum One
LOGIN_ATTEMPTS = 10
LOGIN_WINDOW_SECONDS = 300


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
    onboarded: bool = Field(default=False, description="False until the account has chosen a username")


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=255, description="Username or email")
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class PasswordChange(BaseModel):
    current_password: str | None = Field(default=None, max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


def _token_response(user: User, chain: int) -> TokenResponse:
    token, principal = issue_access_token(user.wallet_address, user.id, chain)
    return TokenResponse(access_token=token, expires_at=principal.expires_at, address=principal.address,
                         user_id=str(user.id), chain_id=principal.chain_id, onboarded=user.onboarded_at is not None)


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
    user.last_seen_at = datetime.now(timezone.utc)
    await db.commit()
    return _token_response(user, message.chain_id)


@router.post("/login", response_model=TokenResponse, summary="Sign in with a username or email and a password",
             responses={401: {"description": "Wrong credentials"}, 429: {"description": "Too many attempts"}})
async def login(
    body: LoginRequest,
    request: Request,
    db: DbSession,
    store: Annotated[AuthStore, Depends(get_auth_store)],
) -> TokenResponse:
    identifier = body.identifier.strip().lower()
    # Throttle guessing per account name and per client address (hashed: the key never holds the identifier).
    client_host = request.client.host if request.client else "unknown"
    for scope, limit in ((f"id:{identifier}", LOGIN_ATTEMPTS), (f"ip:{client_host}", LOGIN_ATTEMPTS * 5)):
        key = "login:" + hashlib.sha256(scope.encode()).hexdigest()[:32]
        if await store.hit(key, LOGIN_WINDOW_SECONDS) > limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                "Too many sign-in attempts; wait a few minutes and try again")

    user = (await db.execute(
        select(User).where(or_(func.lower(User.username) == identifier, func.lower(User.email) == identifier))
    )).scalars().first()
    # verify_password runs even for unknown accounts, so response time does not reveal which names exist.
    if not verify_password(body.password, user.password_hash if user else None) or user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username, email or password")
    user.last_seen_at = datetime.now(timezone.utc)
    await db.commit()
    return _token_response(user, chain_id())


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT, summary="Set or change the account's password")
async def set_password(body: PasswordChange, user: CurrentUser, db: DbSession) -> Response:
    if user.password_hash and not verify_password(body.current_password or "", user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/demo-accounts", summary="Seeded demo accounts (only when DEMO_MODE=true)")
async def demo_accounts(db: DbSession) -> dict:
    """The frontend's one-click demo sign-in lists these. The accounts are Anvil's public development wallets, so
    this is only ever enabled on a local chain."""
    if not demo_mode():
        return {"enabled": False, "accounts": []}
    users = (await db.execute(
        select(User).where(User.is_demo.is_(True)).order_by(User.demo_role, User.created_at, User.username)
    )).scalars().all()
    return {"enabled": True, "password": DEMO_PASSWORD,
            "accounts": [{**views.user_card(u), "role": u.demo_role or "client"} for u in users]}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current access token")
async def logout(principal: CurrentPrincipal, store: Annotated[AuthStore, Depends(get_auth_store)]) -> Response:
    await store.revoke(principal.jti, int(principal.expires_at.timestamp()))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
