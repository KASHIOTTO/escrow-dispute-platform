"""JWT access tokens (HS256) issued after a successful Sign-In with Ethereum."""
from __future__ import annotations
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import jwt
from app.core.config import env_int, env_str

logger = logging.getLogger("escrow.auth")

ALGORITHM = "HS256"
DEFAULT_ISSUER = "escrow-backend"
DEFAULT_AUDIENCE = "escrow-frontend"
MIN_SECRET_BYTES = 32


class TokenError(Exception):
    """The bearer token is missing, malformed, expired or not issued by this API."""


@dataclass(frozen=True)
class Principal:
    """The authenticated caller, as carried in the JWT."""

    address: str  # EIP-55 checksummed wallet address (JWT `sub`)
    user_id: uuid.UUID
    chain_id: int
    jti: str
    expires_at: datetime


@lru_cache(maxsize=1)
def _ephemeral_secret() -> str:
    logger.warning("JWT_SECRET is not set: using a random per-process secret; tokens will not survive a restart")
    return secrets.token_urlsafe(48)


def _secret() -> str:
    configured = env_str("JWT_SECRET")
    if not configured:
        return _ephemeral_secret()
    if len(configured.encode()) < MIN_SECRET_BYTES:
        logger.warning("JWT_SECRET is shorter than %d bytes; use a longer random value", MIN_SECRET_BYTES)
    return configured


def token_ttl() -> timedelta:
    return timedelta(seconds=env_int("JWT_TTL_SECONDS", 12 * 3600))


def issue_access_token(address: str, user_id: uuid.UUID, chain_id: int,
                       now: datetime | None = None) -> tuple[str, Principal]:
    now = now or datetime.now(timezone.utc)
    expires_at = (now + token_ttl()).replace(microsecond=0)
    principal = Principal(address=address, user_id=user_id, chain_id=chain_id, jti=uuid.uuid4().hex,
                          expires_at=expires_at)
    claims = {
        "sub": address,
        "uid": str(user_id),
        "chain_id": chain_id,
        "jti": principal.jti,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": env_str("JWT_ISSUER", DEFAULT_ISSUER),
        "aud": env_str("JWT_AUDIENCE", DEFAULT_AUDIENCE),
    }
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), principal


def decode_access_token(token: str) -> Principal:
    try:
        claims = jwt.decode(
            token,
            _secret(),
            algorithms=[ALGORITHM],  # pinned: rejects alg=none and algorithm-confusion tokens
            audience=env_str("JWT_AUDIENCE", DEFAULT_AUDIENCE),
            issuer=env_str("JWT_ISSUER", DEFAULT_ISSUER),
            options={"require": ["sub", "uid", "jti", "exp", "iat", "iss", "aud"]},
            leeway=5,
        )
        return Principal(
            address=claims["sub"],
            user_id=uuid.UUID(claims["uid"]),
            chain_id=int(claims.get("chain_id", 0)),
            jti=claims["jti"],
            expires_at=datetime.fromtimestamp(claims["exp"], tz=timezone.utc),
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("Token has expired; sign in again") from exc
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise TokenError("Invalid access token") from exc