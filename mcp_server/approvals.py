from __future__ import annotations

import json
import sys
import time
import uuid

from target_app.common.config import RUNTIME_DIR

FILE = RUNTIME_DIR / "approvals.json"
TTL_S = 900
ACTIONS = {"restart_service", "rollback_change"}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(data: dict) -> None:
    FILE.write_text(json.dumps(data, indent=2))


def grant(action: str, service: str, approved_by: str = "human") -> str:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    data = _load()
    aid = "appr_" + uuid.uuid4().hex[:8]
    data[aid] = {"action": action, "service": service, "approved_by": approved_by, "granted_at": time.time(), "used": False}
    _save(data)
    return aid


def consume(approval_id: str, action: str, service: str) -> str | None:
    """Return None if the approval is valid (and mark it used), else a reason string."""
    data = _load()
    a = data.get(approval_id)
    if not a:
        return "unknown approval_id"
    if a["used"]:
        return "approval already used"
    if time.time() - a["granted_at"] > TTL_S:
        return "approval expired"
    if a["action"] != action or a["service"] != service:
        return f"approval was granted for {a['action']} on {a['service']}, not {action} on {service}"
    a["used"] = True
    _save(data)
    return None


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "grant":
        print(grant(sys.argv[2], sys.argv[3], approved_by="manual"))
    else:
        sys.exit(__doc__)
