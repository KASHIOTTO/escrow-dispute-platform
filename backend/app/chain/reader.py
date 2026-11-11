"""Cached read-only views of the deployed contracts, for values the API shows but does not own.

Everything here is best effort: when the node is unreachable the callers get the documented defaults, so pages
still render (the browser reads the authoritative numbers from the chain itself before sending a transaction).
"""
from __future__ import annotations
import asyncio
import logging
import time
from typing import Any
from web3 import AsyncHTTPProvider, AsyncWeb3
from app.chain.abi import COURT_ABI, ESCROW_ABI
from app.core import config

logger = logging.getLogger("escrow.chain")
_TTL_SECONDS = 300.0
_FAILURE_TTL_SECONDS = 20.0
_cache: dict[str, tuple[float, Any]] = {}
_w3: dict[str, AsyncWeb3] = {}

DEFAULT_REVIEW_PERIOD_SECONDS = 3 * 24 * 3600


def _client() -> AsyncWeb3:
    url = config.rpc_url()
    if url not in _w3:
        _w3[url] = AsyncWeb3(AsyncHTTPProvider(url, request_kwargs={"timeout": 3}))
    return _w3[url]


async def _cached(key: str, loader, default: Any) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and hit[0] > now:
        return hit[1]
    try:
        value = await asyncio.wait_for(loader(), timeout=4)
        _cache[key] = (now + _TTL_SECONDS, value)
        return value
    except Exception as exc:  # node down, contract missing, ...
        logger.debug("Chain read %s failed: %s", key, exc)
        _cache[key] = (now + _FAILURE_TTL_SECONDS, default)
        return default


def clear_cache() -> None:
    _cache.clear()


async def review_period_seconds() -> int:
    """How long a client has to approve or dispute a delivery before it is released automatically."""
    async def load() -> int:
        escrow = _client().eth.contract(address=AsyncWeb3.to_checksum_address(config.escrow_address()), abi=ESCROW_ABI)
        return int(await escrow.functions.reviewPeriod().call())

    default = config.env_int("ESCROW_REVIEW_PERIOD_SECONDS", DEFAULT_REVIEW_PERIOD_SECONDS)
    return await _cached(f"review:{config.rpc_url()}:{config.escrow_address()}", load, default)


async def court_parameters(address: str) -> dict[str, Any] | None:
    """Fees, durations and pool size of one JurorCourt, or None when it cannot be read."""
    async def load() -> dict[str, Any]:
        court = _client().eth.contract(address=AsyncWeb3.to_checksum_address(address), abi=COURT_ABI)
        fee, commit, reveal, appeal, pool, min_stake, count = await asyncio.gather(
            court.functions.baseArbitrationFee().call(), court.functions.commitDuration().call(),
            court.functions.revealDuration().call(), court.functions.appealDuration().call(),
            court.functions.jurorPoolSize().call(), court.functions.MIN_STAKE().call(),
            court.functions.disputeCount().call(),
        )
        return {"arbitration_fee_wei": str(fee), "commit_seconds": int(commit), "reveal_seconds": int(reveal),
                "appeal_seconds": int(appeal), "juror_pool_size": int(pool), "min_stake": str(min_stake),
                "dispute_count": int(count)}

    return await _cached(f"court:{config.rpc_url()}:{address.lower()}", load, None)


async def head_block() -> int | None:
    try:
        return int(await asyncio.wait_for(_client().eth.block_number, timeout=3))
    except Exception:
        return None
