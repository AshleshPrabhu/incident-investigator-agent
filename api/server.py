import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.incidentforge import router as incidentforge_router

app = FastAPI(title="IncidentForge API", version="0.1.0")

origins = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
).split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(incidentforge_router, prefix="/api/incidentforge")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "incidentforge-api"}