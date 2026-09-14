from fastapi import FastAPI

app = FastAPI(
    title="Decentralized Escrow API",
    version="0.1.0",
    description="Backend service layer for escrow metadata and dispute management"
)

@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "escrow-backend"}