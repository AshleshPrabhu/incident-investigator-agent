from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from datetime import datetime, timezone

import httpx

from target_app.common.config import RUNTIME_DIR, SERVICES

RESET_FLAG = RUNTIME_DIR / "reset_in_progress"
ALERT_LOG = RUNTIME_DIR / "alerts.jsonl"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Thresholds:
    def __init__(self, a):
        self.min_requests = a.min_requests
        self.error_rate = a.error_rate
        self.p95_ms = a.p95_ms
        self.memory_mb = a.memory_mb
        self.queue_depth = a.queue_depth
        self.worker_stale_s = a.worker_stale_s


def fetch(client: httpx.Client, port: int, window: int):
    base = f"http://127.0.0.1:{port}"
    try:
        health = client.get(f"{base}/health").json()
        metrics = client.get(f"{base}/metrics", params={"window": window}).json()
        return health, metrics
    except (httpx.TransportError, ValueError):
        return None, None


def evaluate(service: str, health, metrics, t: Thresholds) -> dict[str, tuple[str, str, dict]]:
    out: dict[str, tuple[str, str, dict]] = {}
    if health is None:
        out["service_down"] = ("critical", f"{service}: not responding (connection refused or timeout)", {})
        return out
    status = health.get("status")
    if status == "unhealthy":
        out["health_unhealthy"] = ("critical", f"{service}: health check reports unhealthy", {"checks": health.get("checks")})
    elif status == "degraded":
        out["health_degraded"] = ("warning", f"{service}: health check reports degraded", {"checks": health.get("checks")})
    n = metrics.get("requests_in_window", 0)
    if n >= t.min_requests and metrics.get("error_rate", 0) >= t.error_rate:
        out["high_error_rate"] = ("critical",
            f"{service}: {metrics['error_rate']:.0%} of requests failed with 5xx in the last "
            f"{metrics['window_s']}s ({n} requests)",
            {"error_rate": metrics["error_rate"], "status_codes": metrics.get("status_codes")})
    p95 = metrics.get("latency_ms", {}).get("p95", 0)
    if n >= t.min_requests and p95 >= t.p95_ms:
        out["high_latency"] = ("warning", f"{service}: p95 latency {p95:.0f} ms over the last " f"{metrics['window_s']}s", {"p95_ms": p95})
    mem = metrics.get("process", {}).get("memory_mb", 0)
    if mem >= t.memory_mb:
        out["high_memory"] = ("warning", f"{service}: process memory {mem:.0f} MB", {"memory_mb": mem})
    w = metrics.get("worker")
    if w and ((w.get("queue_depth") or 0) >= t.queue_depth or w.get("seconds_since_last_success", 0) >= t.worker_stale_s):
        out["worker_backlog"] = ("warning",
            f"{service}: {w.get('queue_depth')} paid orders waiting; "
            f"{w.get('seconds_since_last_success')}s since last successful loop",
            {"queue_depth": w.get("queue_depth"),
             "seconds_since_last_success": w.get("seconds_since_last_success")})
    return out


class Watcher:
    def __init__(self, args):
        self.args = args
        self.t = Thresholds(args)
        self.state: dict[tuple[str, str], dict] = {}
        self.pending: list[dict] = []
        self.pending_since: float | None = None
        self.open_incident: str | None = None
        self.client = httpx.Client(timeout=4.0)

    def send(self, payload: dict) -> None:
        with open(ALERT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")
        print(f"[{payload['ts']}] {payload['type']} {payload['incident_id']}: " + "; ".join(a["summary"] for a in payload.get("alerts", [])), flush=True)
        if self.args.webhook:
            try:
                httpx.post(self.args.webhook, json=payload, timeout=5)
            except httpx.HTTPError:
                print(f"   (webhook {self.args.webhook} unreachable; saved to alerts.jsonl)", flush=True)

    def poll(self) -> None:
        seen: set[tuple[str, str]] = set()
        for service, port in SERVICES.items():
            health, metrics = fetch(self.client, port, self.args.window)
            for rule, (sev, summary, observed) in evaluate(service, health, metrics, self.t).items():
                key = (service, rule)
                seen.add(key)
                st = self.state.setdefault(key, {"bad": 0, "good": 0, "active": False})
                st["bad"] += 1
                st["good"] = 0
                if not st["active"] and st["bad"] >= self.args.confirm:
                    st["active"] = True
                    self.pending.append({"alert_id": uuid.uuid4().hex[:8], "ts": now(), "service": service,
                                         "rule": rule, "severity": sev, "summary": summary,
                                         "observed": observed})
                    self.pending_since = self.pending_since or time.time()
        for key, st in self.state.items():
            if key not in seen:
                st["good"] += 1
                st["bad"] = 0
                if st["active"] and st["good"] >= self.args.clear_polls:
                    st["active"] = False
        self.flush()

    def flush(self) -> None:
        active = any(s["active"] for s in self.state.values())
        if self.pending and time.time() - (self.pending_since or 0) >= self.args.grace:
            kind = "incident_update" if self.open_incident else "incident_opened"
            self.open_incident = self.open_incident or "inc_" + uuid.uuid4().hex[:6]
            self.send({"type": kind, "incident_id": self.open_incident, "ts": now(), "alerts": self.pending})
            self.pending, self.pending_since = [], None
        if self.open_incident and not active and not self.pending:
            self.send({"type": "incident_resolved", "incident_id": self.open_incident, "ts": now(), "alerts": []})
            self.open_incident = None

    def run(self) -> None:
        print(f"watching {list(SERVICES)} every {self.args.interval}s -> "
              f"{self.args.webhook or 'no webhook'}", flush=True)
        while True:
            if RESET_FLAG.exists():
                self.state.clear(); self.pending.clear(); self.pending_since = None; self.open_incident = None
            else:
                self.poll()
            time.sleep(self.args.interval)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--confirm", type=int, default=2, help="consecutive bad polls before alerting")
    ap.add_argument("--clear-polls", type=int, default=3)
    ap.add_argument("--grace", type=float, default=8, help="seconds to batch alerts into one incident")
    ap.add_argument("--window", type=int, default=20, help="metrics window in seconds")
    ap.add_argument("--min-requests", type=int, default=10)
    ap.add_argument("--error-rate", type=float, default=0.15)
    ap.add_argument("--p95-ms", type=float, default=3500)
    ap.add_argument("--memory-mb", type=float, default=300)
    ap.add_argument("--queue-depth", type=int, default=30)
    ap.add_argument("--worker-stale-s", type=float, default=20)
    ap.add_argument("--webhook", default=os.environ.get("AGENT_WEBHOOK_URL", "http://127.0.0.1:9000/alerts"))
    try:
        Watcher(ap.parse_args()).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
