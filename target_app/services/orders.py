"""Orders service (port 8001). Writes orders to Postgres, calls payments."""
from __future__ import annotations

import uuid

import httpx
import uvicorn
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..common.app_factory import create_app
from ..common.clients import http, probe_health, rid_headers
from ..common.config import SERVICES, get_section
from ..common.db import check_db, db_conn, pool_stats
from ..common.hooks import apply_faults
from ..common.logging_setup import get_logger, log_event

SERVICE = "orders"
log = get_logger(SERVICE)


class Item(BaseModel):
    sku: str
    qty: int = Field(ge=1, le=20)
    price_cents: int = Field(gt=0)


class OrderRequest(BaseModel):
    user_id: str
    items: list[Item] = Field(min_length=1)


def health() -> tuple[str, dict]:
    db = check_db()
    payments = probe_health(get_section(SERVICE)["payments_url"])
    if db != "ok":
        return "unhealthy", {"db": db, "payments": payments}
    return ("ok" if payments == "ok" else "degraded"), {"db": db, "payments": payments}


app = create_app(SERVICE, health_fn=health, extra_metrics_fn=lambda: {"db_pool": pool_stats()})


def set_status(order_id: str, status: str) -> None:
    with db_conn(SERVICE) as conn:
        conn.execute("UPDATE orders SET status=%s, updated_at=now() WHERE id=%s", (status, order_id))


@app.post("/orders")
def create_order(req: OrderRequest):
    apply_faults(SERVICE)
    cfg = get_section(SERVICE)
    order_id = "ord_" + uuid.uuid4().hex[:10]
    amount = sum(i.qty * i.price_cents for i in req.items)

    with db_conn(SERVICE) as conn:
        conn.execute(
            "INSERT INTO orders (id, user_id, amount_cents, status) VALUES (%s,%s,%s,'pending')",
            (order_id, req.user_id, amount),
        )
    log_event(log, "info", "order created", order_id=order_id, amount_cents=amount)

    try:
        r = http.post(cfg["payments_url"] + "/charge",
                      json={"order_id": order_id, "amount_cents": amount},
                      headers=rid_headers(), timeout=cfg["payments_timeout_s"])
    except httpx.TimeoutException:
        set_status(order_id, "payment_timeout")
        log_event(log, "error", "payments call timed out", order_id=order_id,
                  timeout_s=cfg["payments_timeout_s"])
        raise HTTPException(504, "payment service timed out")
    except httpx.TransportError as exc:
        set_status(order_id, "payment_error")
        log_event(log, "error", "payments service unreachable", order_id=order_id,
                  error=type(exc).__name__)
        raise HTTPException(502, "payment service unreachable")

    if r.status_code == 200:
        set_status(order_id, "paid")
        return {"order_id": order_id, "status": "paid", "amount_cents": amount}
    if r.status_code == 402:
        set_status(order_id, "payment_declined")
        log_event(log, "warning", "payment declined", order_id=order_id)
        raise HTTPException(402, "payment declined")
    set_status(order_id, "payment_error")
    log_event(log, "error", "payments returned error", order_id=order_id, upstream_status=r.status_code)
    raise HTTPException(502, "payment service error")


@app.get("/orders/{order_id}")
def get_order(order_id: str):
    apply_faults(SERVICE)
    with db_conn(SERVICE) as conn:
        row = conn.execute(
            "SELECT id AS order_id, user_id, amount_cents, status, created_at, updated_at "
            "FROM orders WHERE id=%s", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, "order not found")
    row["created_at"] = row["created_at"].isoformat()
    row["updated_at"] = row["updated_at"].isoformat()
    return row


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=SERVICES[SERVICE], access_log=False)
