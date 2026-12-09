from __future__ import annotations

import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .db import DBUnavailable, close_pool, init_pool
from .logging_setup import get_logger, log_event, request_id_var
from .metrics import Metrics

QUIET_PATHS = {"/health", "/metrics"} 


def create_app(
    service: str,
    *,
    uses_db: bool = True,
    health_fn: Callable[[], tuple[str, dict]] | None = None,
    extra_metrics_fn: Callable[[], dict] | None = None,
    on_startup: Callable[[], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    log = get_logger(service)
    metrics = Metrics(service)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if uses_db:
            init_pool(service)
        if on_startup:
            on_startup()
        log_event(log, "info", "service started", pid=os.getpid())
        yield
        if on_shutdown:
            on_shutdown()
        if uses_db:
            close_pool()
        log_event(log, "info", "service stopped")

    app = FastAPI(title=service, lifespan=lifespan)

    @app.exception_handler(StarletteHTTPException)
    async def http_exc(request: Request, exc: StarletteHTTPException):
        request.state.error_detail = str(exc.detail)
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    @app.exception_handler(DBUnavailable)
    async def db_exc(request: Request, exc: DBUnavailable):
        request.state.error_detail = str(exc)
        return JSONResponse({"detail": "database unavailable"}, status_code=503)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        path = request.url.path
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        quiet = path in QUIET_PATHS
        start = time.perf_counter()
        metrics.inflight += 1
        error = None
        try:
            response = await call_next(request)
            status = response.status_code
            error = getattr(request.state, "error_detail", None)
        except Exception as exc:  # noqa: BLE001 - unhandled error in a handler
            status = 500
            error = f"{type(exc).__name__}: {exc}"
            response = JSONResponse({"detail": "internal server error"}, status_code=500)
        finally:
            metrics.inflight -= 1
        latency_ms = (time.perf_counter() - start) * 1000
        if not quiet:
            metrics.record(latency_ms, status)
            level = "error" if status >= 500 else "warning" if status >= 400 else "info"
            fields = {"method": request.method, "path": path, "status": status,
                      "latency_ms": round(latency_ms, 1)}
            if error:
                fields["error"] = error
            log_event(log, level, "request completed", **fields)
        response.headers["X-Request-ID"] = rid
        request_id_var.reset(token)
        return response

    @app.get("/health")
    def health():
        if health_fn:
            status, checks = health_fn()
        else:
            status, checks = "ok", {}
        body = {"service": service, "status": status,
                "uptime_s": round(time.time() - metrics.started, 1), "checks": checks}
        return JSONResponse(body, status_code=503 if status == "unhealthy" else 200)

    @app.get("/metrics")
    def metrics_endpoint():
        return metrics.snapshot(extra=extra_metrics_fn() if extra_metrics_fn else None)

    return app
