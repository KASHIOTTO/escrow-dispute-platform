"""Keeper configuration (environment variables documented in .env.example)."""
from __future__ import annotations
from dataclasses import dataclass, field
from app.core.config import env_float, env_int, env_list, env_str

# Anvil account #9: a public dev key so `docker compose up` works out of the box. Never use it on a real network.
ANVIL_KEEPER_KEY = "0x2a871d0798f97d79848a013d4936a73bf4cc922c825d33c1cf7073dff6d409c6"


@dataclass(frozen=True)
class KeeperSettings:
    rpc_url: str
    escrow_address: str
    redis_url: str
    private_key: str = ""
    court_addresses: tuple[str, ...] = field(default_factory=tuple)
    queue_name: str = "escrow-keepers"
    grace_seconds: float = 2.0
    poll_interval: float = 2.0
    start_block: int = 0
    confirmations: int = 0
    batch_size: int = 2000
    max_attempts: int = 10
    backoff_ms: int = 2000
    tx_timeout: float = 120.0

    @classmethod
    def from_env(cls, *, require_key: bool = True) -> "KeeperSettings":
        settings = cls(
            rpc_url=env_str("RPC_URL", "http://localhost:8545"),
            escrow_address=env_str("ESCROW_CONTRACT_ADDRESS"),
            redis_url=env_str("REDIS_URL"),
            private_key=env_str("KEEPER_PRIVATE_KEY"),
            court_addresses=tuple(env_list("ARBITRATOR_CONTRACT_ADDRESS")),
            queue_name=env_str("KEEPER_QUEUE_NAME", "escrow-keepers"),
            grace_seconds=env_float("KEEPER_GRACE_SECONDS", 2.0),
            poll_interval=env_float("KEEPER_POLL_INTERVAL_SECONDS", 2.0),
            start_block=env_int("KEEPER_START_BLOCK", env_int("INDEXER_START_BLOCK", 0)),
            confirmations=env_int("KEEPER_CONFIRMATIONS", 0),
            batch_size=env_int("KEEPER_BLOCK_BATCH_SIZE", 2000),
            max_attempts=env_int("KEEPER_MAX_ATTEMPTS", 10),
            backoff_ms=env_int("KEEPER_BACKOFF_MS", 2000),
            tx_timeout=env_float("KEEPER_TX_TIMEOUT_SECONDS", 120.0),
        )
        missing = [name for name, value in (("ESCROW_CONTRACT_ADDRESS", settings.escrow_address),
                                            ("REDIS_URL", settings.redis_url)) if not value]
        if require_key and not settings.private_key:
            missing.append("KEEPER_PRIVATE_KEY")
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
        return settings