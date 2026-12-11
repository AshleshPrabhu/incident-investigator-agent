from __future__ import annotations

from target_app import process_manager as pm
from target_app.common.deploylog import append_event
from target_app.common.config import SERVICES
from target_app.supervisor import PORT as SUPERVISOR_PORT
from .injector import load_active, save_active, undo_fault
import time
import httpx

def _wait_healthy(service: str, timeout: float = 20) -> dict:
    end = time.time() + timeout
    last = {"status": "not_responding"}

    while time.time() < end:
        try:
            response = httpx.get(
                f"http://127.0.0.1:{SERVICES[service]}/health",
                timeout=2,
            )
            last = response.json()
            if last.get("status") == "ok":
                return last
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(0.5)

    return last

def _restart(service: str, actor: str) -> int:
    """Ask the long-lived supervisor to restart."""
    try:
        r = httpx.post(
            f"http://127.0.0.1:{SUPERVISOR_PORT}/restart",
            json={"service": service, "actor": actor},
            timeout=60,
        )
        r.raise_for_status()
        return r.json()["pid"]
    except httpx.HTTPError:
        return pm.restart(service, actor)


def _clear(service: str, scope: str) -> list[dict]:
    keep, cleared = [], []
    for r in load_active():
        if r["role"] == "root_cause" and r["service"] == service and r["clears_on"] == scope:
            undo_fault(r["params"], r["undo"], restart_after=False)
            cleared.append(r)
        else:
            keep.append(r)
    save_active(keep)
    return cleared


def restart_service(service: str, actor: str = "agent") -> dict:
    pid = _restart(service, actor)
    cleared = _clear(service, "restart")
    health = _wait_healthy(service)

    return {
        "action": "restart_service",
        "service": service,
        "new_pid": pid,
        "health": health,
        "healthy": health.get("status") == "ok",
        "note": "service restarted",
    }


def rollback(service: str, actor: str = "agent") -> dict:
    cleared = _clear(service, "rollback")
    if not cleared:
        return {
                "action": "rollback", "service": service, "rolled_back": 0,
                "note": "no recent change on this service could be rolled back"
            }
    append_event("rollback", service, f"rolled back recent change on {service}", actor=actor)
    restart_needed = sorted({r["params"]["restart_service"] for r in cleared if r["params"].get("restart_service")})
    return {
            "action": "rollback", "service": service, "rolled_back": len(cleared),
            "restart_required": restart_needed,
            "note": "settings restored" + (f"; restart {restart_needed} for them to take effect" if restart_needed else "")
        }
