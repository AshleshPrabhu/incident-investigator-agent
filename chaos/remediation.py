from __future__ import annotations

from target_app import process_manager as pm
from target_app.common.deploylog import append_event

from .injector import load_active, save_active, undo_fault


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
    pid = pm.restart(service, actor=actor)
    cleared = _clear(service, "restart")
    return {
            "action": "restart_service", "service": service, "new_pid": pid,
            "note": "service restarted"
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
