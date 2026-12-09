from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timedelta, timezone

from .config import RUNTIME_DIR

LOG_PATH = RUNTIME_DIR / "deploy_log.jsonl"


def append_event(event_type: str, service: str, summary: str, details: dict | None = None, actor: str = "system", minutes_ago: float = 0) -> dict:
    when = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    rec = {
        "ts": when.isoformat(timespec="seconds"),
        "id": uuid.uuid4().hex[:8],
        "type": event_type,
        "service": service,
        "actor": actor,
        "summary": summary,
        "details": details or {},
    }
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def read_events(limit: int = 50) -> list[dict]:
    if not LOG_PATH.exists():
        return []
    events = [json.loads(l) for l in LOG_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    events.sort(key=lambda e: e["ts"])
    return events[-limit:]


def clear_events() -> None:
    LOG_PATH.write_text("", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Append an event to the deploy log")
    ap.add_argument("--type", required=True, help="deploy | config_change | service_started | ...")
    ap.add_argument("--service", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--actor", default="engineer")
    args = ap.parse_args()
    print(append_event(args.type, args.service, args.summary, actor=args.actor))
