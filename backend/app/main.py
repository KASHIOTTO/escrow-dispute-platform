from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router
from app.core.config import env_list

app = FastAPI(
    title="Decentralized Escrow API",
    version="0.1.0",
    description="Backend service layer for escrow metadata and dispute management"
)

# The Vite SPA (http://localhost:5173) calls this API from the browser, so CORS must be enabled.
app.add_middleware(
    CORSMiddleware,
    allow_origins=env_list("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Mounts POST /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit
app.include_router(api_router)


@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "escrow-backend"}
