from __future__ import annotations

import httpx

from .logging_setup import request_id_var

http = httpx.Client(limits=httpx.Limits(max_connections=100))


def rid_headers() -> dict:
    return {"X-Request-ID": request_id_var.get()}


def probe_health(base_url: str) -> str:
    """Return 'ok' / 'degraded' / 'unhealthy' / 'unreachable' for a downstream service."""
    try:
        r = http.get(f"{base_url}/health", timeout=1.0)
        return r.json().get("status", "unknown")
    except httpx.TransportError:
        return "unreachable"
    except Exception: 
        return "unknown"
