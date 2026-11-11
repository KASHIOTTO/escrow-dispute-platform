import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    agreements, auth, conversations, disputes, ipfs, juror, meta, notifications, orders, realtime, services, users,
)
from app.api.routes import router as deliverables_router
from app.core.config import env_bool, env_list

logger = logging.getLogger("escrow.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """EMBED_INDEXER=true runs the chain indexer inside the API process (Playwright E2E and one-process demos)."""
    stop = asyncio.Event()
    tasks: list[asyncio.Task] = []
    if env_bool("EMBED_INDEXER"):
        from app.indexer.worker import IndexerSettings, run as run_indexer

        tasks.append(asyncio.create_task(run_indexer(IndexerSettings.from_env(), stop), name="embedded-indexer"))
        logger.info("Embedded indexer started")
    try:
        yield
    finally:
        stop.set()
        for task in tasks:
            try:
                await asyncio.wait_for(task, timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
        await realtime.hub.close()


app = FastAPI(
    title="Pact API",
    version="1.0.0",
    description=(
        "Pact: a freelance marketplace with milestone escrow and decentralized dispute resolution. Browse listings "
        "without an account; to act, sign in with Ethereum (GET /api/v1/auth/nonce, POST /api/v1/auth/verify) or "
        "with a password (POST /api/v1/auth/login) and send the returned JWT as a Bearer token."
    ),
    lifespan=lifespan,  
)

# The Vite SPA (http://localhost:5173) calls this API from the browser, so CORS must be enabled.
app.add_middleware(
    CORSMiddleware,
    allow_origins=env_list("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(users.profiles_router)
app.include_router(meta.router)
app.include_router(services.router)
app.include_router(orders.router)
app.include_router(conversations.router)
app.include_router(notifications.router)
app.include_router(agreements.router)
# POST /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit
app.include_router(deliverables_router)
app.include_router(disputes.router)
app.include_router(juror.router)
app.include_router(ipfs.router)
app.include_router(realtime.router)


@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "escrow-backend"}
