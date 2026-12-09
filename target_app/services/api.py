"""API gateway (port 8000). Public entry point; calls the orders service."""
from __future__ import annotations

import httpx
import uvicorn
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..common.app_factory import create_app
from ..common.clients import http, probe_health, rid_headers
from ..common.config import SERVICES, get_section
from ..common.hooks import apply_faults
from ..common.logging_setup import get_logger, log_event

SERVICE = "api"
log = get_logger(SERVICE)


class Item(BaseModel):
    sku: str
    qty: int = Field(ge=1, le=20)
    price_cents: int = Field(gt=0)


class CheckoutRequest(BaseModel):
    user_id: str
    items: list[Item] = Field(min_length=1)


def health() -> tuple[str, dict]:
    orders = probe_health(get_section(SERVICE)["orders_url"])
    return ("ok" if orders == "ok" else "degraded"), {"orders": orders}


app = create_app(SERVICE, uses_db=False, health_fn=health)


def call_orders(method: str, path: str, **kwargs) -> httpx.Response:
    cfg = get_section(SERVICE)
    try:
        return http.request(method, cfg["orders_url"] + path, headers=rid_headers(),
                            timeout=cfg["orders_timeout_s"], **kwargs)
    except httpx.TimeoutException:
        log_event(log, "error", "orders service timed out", timeout_s=cfg["orders_timeout_s"])
        raise HTTPException(504, "orders service timed out")
    except httpx.TransportError as exc:
        log_event(log, "error", "orders service unreachable", error=type(exc).__name__)
        raise HTTPException(502, "orders service unreachable")


def relay(r: httpx.Response) -> dict:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", "upstream error")
        except ValueError:
            detail = "upstream error"
        raise HTTPException(r.status_code, detail)
    return r.json()


@app.post("/checkout")
def checkout(req: CheckoutRequest):
    apply_faults(SERVICE)
    return relay(call_orders("POST", "/orders", json=req.model_dump()))


@app.get("/orders/{order_id}")
def get_order(order_id: str):
    apply_faults(SERVICE)
    return relay(call_orders("GET", f"/orders/{order_id}"))


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=SERVICES[SERVICE], access_log=False)
