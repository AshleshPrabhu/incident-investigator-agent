"""Background worker (port 8003). Fulfils paid orders; HTTP only for health/metrics."""
from __future__ import annotations

import threading
import time

import uvicorn

from ..common.app_factory import create_app
from ..common.config import SERVICES, get_section
from ..common.db import check_db, db_conn, pool_stats
from ..common.hooks import apply_faults
from ..common.logging_setup import get_logger, log_event

SERVICE = "worker"
log = get_logger(SERVICE)
stop_event = threading.Event()
state = {"processed_total": 0, "loop_errors": 0, "last_success": time.time(), "queue_depth": None}


def loop() -> None:
    while not stop_event.is_set():
        cfg = get_section(SERVICE)
        try:
            apply_faults(SERVICE)
            with db_conn(SERVICE) as conn:
                rows = conn.execute(
                    "SELECT id FROM orders WHERE status='paid' ORDER BY created_at "
                    "LIMIT %s FOR UPDATE SKIP LOCKED", (int(cfg["batch_size"]),)).fetchall()
                if rows:
                    ids = [r["id"] for r in rows]
                    conn.execute("UPDATE orders SET status='fulfilled', updated_at=now() "
                                 "WHERE id = ANY(%s)", (ids,))
                depth = conn.execute(
                    "SELECT count(*) AS n FROM orders WHERE status='paid'").fetchone()["n"]
            if rows:
                log_event(log, "info", "orders fulfilled", count=len(rows))
            state.update(processed_total=state["processed_total"] + len(rows),
                         last_success=time.time(), queue_depth=depth)
        except Exception as exc:  # noqa: BLE001
            state["loop_errors"] += 1
            log_event(log, "error", "worker loop failed", error=f"{type(exc).__name__}: {exc}")
        stop_event.wait(float(cfg["poll_interval_s"]))


def health() -> tuple[str, dict]:
    db = check_db()
    age = round(time.time() - state["last_success"], 1)
    checks = {"db": db, "seconds_since_last_successful_loop": age}
    if db != "ok":
        return "unhealthy", checks
    return ("degraded" if age > 30 else "ok"), checks


def extra() -> dict:
    return {"worker": {"processed_total": state["processed_total"],
                       "loop_errors": state["loop_errors"],
                       "queue_depth": state["queue_depth"],
                       "seconds_since_last_success": round(time.time() - state["last_success"], 1)},
            "db_pool": pool_stats()}


def start_thread() -> None:
    threading.Thread(target=loop, name="worker-loop", daemon=True).start()


app = create_app(SERVICE, health_fn=health, extra_metrics_fn=extra,
                 on_startup=start_thread, on_shutdown=stop_event.set)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=SERVICES[SERVICE], access_log=False)
