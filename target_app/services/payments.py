"""Payments service (port 8002). Records charges; a few percent are declined."""
from __future__ import annotations

import random
import uuid

import uvicorn
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..common.app_factory import create_app
from ..common.config import SERVICES, get_section
from ..common.db import check_db, db_conn, pool_stats
from ..common.hooks import apply_faults
from ..common.logging_setup import get_logger, log_event

SERVICE = "payments"
log = get_logger(SERVICE)


class ChargeRequest(BaseModel):
    order_id: str
    amount_cents: int = Field(gt=0)


def health() -> tuple[str, dict]:
    db = check_db()
    return ("ok" if db == "ok" else "unhealthy"), {"db": db}


app = create_app(SERVICE, health_fn=health, extra_metrics_fn=lambda: {"db_pool": pool_stats()})


@app.post("/charge")
def charge(req: ChargeRequest):
    apply_faults(SERVICE)
    declined = random.random() < get_section(SERVICE)["decline_rate"]  # normal background noise
    status = "declined" if declined else "succeeded"
    with db_conn(SERVICE) as conn:
        conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, status) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (order_id) DO NOTHING",
            ("pay_" + uuid.uuid4().hex[:10], req.order_id, req.amount_cents, status),
        )
    if declined:
        log_event(log, "warning", "charge declined", order_id=req.order_id)
        raise HTTPException(402, "card_declined")
    log_event(log, "info", "charge succeeded", order_id=req.order_id, amount_cents=req.amount_cents)
    return {"order_id": req.order_id, "status": "succeeded"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=SERVICES[SERVICE], access_log=False)
