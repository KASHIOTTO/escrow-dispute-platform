"""Shared FastAPI dependencies: database sessions and route protection."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Annotated, AsyncIterator
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth.store import AuthStore, get_auth_store
from app.auth.tokens import Principal, TokenError, decode_access_token
from app.core.config import env_str
from app.db.models import User
from app.db.session import get_session_factory

LAST_SEEN_RESOLUTION = timedelta(minutes=2)
bearer_scheme = HTTPBearer(auto_error=False, description="JWT from POST /api/v1/auth/verify")


async def get_db() -> AsyncIterator[AsyncSession]:
    if not env_str("DATABASE_URL"):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Database is not configured (set DATABASE_URL)")
    async with get_session_factory()() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


async def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    store: Annotated[AuthStore, Depends(get_auth_store)],
) -> Principal:
    """Route protection: require a valid, unrevoked bearer JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Not authenticated: send 'Authorization: Bearer <token>' (POST /api/v1/auth/verify)")
    try:
        principal = decode_access_token(credentials.credentials)
    except TokenError as exc:
        raise _unauthorized(str(exc)) from exc
    if await store.is_revoked(principal.jti):
        raise _unauthorized("Token has been revoked; sign in again")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def get_current_user(principal: CurrentPrincipal, db: DbSession) -> User:
    user = await db.get(User, principal.user_id)
    if user is None or user.wallet_address != principal.address:
        raise _unauthorized("Account no longer exists; sign in again")
    now = datetime.now(timezone.utc)
    if user.last_seen_at is None or now - user.last_seen_at > LAST_SEEN_RESOLUTION:
        user.last_seen_at = now  # coarse "online" marker: at most one write every few minutes per user
        await db.commit()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    store: Annotated[AuthStore, Depends(get_auth_store)],
    db: DbSession,
) -> User | None:
    """For public pages that show a little more to signed-in users (e.g. saved listings). Never raises."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        return None
    try:
        principal = decode_access_token(credentials.credentials)
    except TokenError:
        return None
    if await store.is_revoked(principal.jti):
        return None
    user = await db.get(User, principal.user_id)
    return user if user is not None and user.wallet_address == principal.address else None


OptionalUser = Annotated[User | None, Depends(get_optional_user)]
