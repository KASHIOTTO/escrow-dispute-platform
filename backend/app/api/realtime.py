"""Live notifications: WS /api/v1/ws pushes indexed chain events to the wallets they concern.

The indexer publishes every committed event to the Redis channel `escrow:notifications` with the participants'
addresses (client, contractor, drawn jurors). Each API process runs one Redis subscriber and fans messages out to
its connected sockets, so a user only ever receives events for agreements and disputes they take part in.

Protocol: connect, then send {"type": "auth", "token": "<JWT>"} as the first message (or pass ?token=). The server
answers {"type": "ready", "address": ...} and then streams {"type": "chain_event", ...} messages.
"""
from __future__ import annotations
import asyncio
import contextlib
import itertools
import json
import logging
from typing import Any
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from app.auth.store import get_auth_store
from app.auth.tokens import TokenError, decode_access_token
from app.core.config import env_str

logger = logging.getLogger("escrow.realtime")
router = APIRouter(tags=["realtime"])

CHANNEL = "escrow:notifications"
QUEUE_SIZE = 100
AUTH_TIMEOUT_SECONDS = 10


class NotificationHub:
    def __init__(self) -> None:
        self._subscribers: dict[int, tuple[str, asyncio.Queue]] = {}
        self._ids = itertools.count(1)
        self._listener: asyncio.Task | None = None

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self, address: str) -> tuple[int, asyncio.Queue]:
        sub_id = next(self._ids)
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subscribers[sub_id] = (address.lower(), queue)
        return sub_id, queue

    def unsubscribe(self, sub_id: int) -> None:
        self._subscribers.pop(sub_id, None)

    def dispatch(self, message: dict[str, Any]) -> int:
        """Deliver to every subscriber listed in message["participants"]. Returns the number of deliveries."""
        participants = {str(p).lower() for p in message.get("participants") or []}
        delivered = 0
        for address, queue in list(self._subscribers.values()):
            if address not in participants:
                continue
            if queue.full():  # slow consumer: drop its oldest message rather than block the hub
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(message)
            delivered += 1
        return delivered

    async def ensure_listener(self) -> None:
        redis_url = env_str("REDIS_URL")
        if redis_url and (self._listener is None or self._listener.done()):
            self._listener = asyncio.create_task(self._listen(redis_url), name="notification-listener")

    async def _listen(self, redis_url: str) -> None:
        from redis.asyncio import Redis

        while True:
            redis = Redis.from_url(redis_url, decode_responses=True)
            try:
                async with redis.pubsub() as pubsub:
                    await pubsub.subscribe(CHANNEL)
                    async for raw in pubsub.listen():
                        if raw.get("type") != "message":
                            continue
                        try:
                            self.dispatch(json.loads(raw["data"]))
                        except (ValueError, TypeError):
                            logger.warning("Dropping malformed notification: %r", raw.get("data"))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Notification listener lost Redis; reconnecting in 2s")
                await asyncio.sleep(2)
            finally:
                await redis.aclose()

    async def close(self) -> None:
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._listener
            self._listener = None


hub = NotificationHub()


async def _authenticate(websocket: WebSocket) -> str | None:
    token = websocket.query_params.get("token")
    if not token:
        try:
            first = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT_SECONDS)
        except (asyncio.TimeoutError, ValueError, WebSocketDisconnect):
            return None
        if not isinstance(first, dict) or first.get("type") != "auth":
            return None
        token = first.get("token")
    if not isinstance(token, str):
        return None
    try:
        principal = decode_access_token(token)
    except TokenError:
        return None
    if await get_auth_store().is_revoked(principal.jti):
        return None
    return principal.address


@router.websocket("/api/v1/ws")
async def notifications(websocket: WebSocket) -> None:
    await websocket.accept()
    address = await _authenticate(websocket)
    if address is None:
        await websocket.send_json({"type": "error", "detail": "authentication required"})
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await hub.ensure_listener()
    sub_id, queue = hub.subscribe(address)
    await websocket.send_json({"type": "ready", "address": address})

    async def pump() -> None:
        while True:
            await websocket.send_json(await queue.get())

    async def drain_client() -> None:
        while True:  # the client only sends pings; returns (raises) when it disconnects
            await websocket.receive_text()

    tasks = [asyncio.create_task(pump()), asyncio.create_task(drain_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        hub.unsubscribe(sub_id)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, Exception):
                await task
        with contextlib.suppress(Exception):
            await websocket.close()