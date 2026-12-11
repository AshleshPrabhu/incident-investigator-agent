import subprocess
import sys
import time
from contextlib import contextmanager

import httpx

from chaos import injector
from chaos.injector import RESET_FLAG
from chaos.selftest import RECEIVED, read_events, settle, spawn, wait_for
from target_app.common.config import RUNTIME_DIR, ROOT, SERVICES
from target_app.process_manager import port_open
from target_app.supervisor import PORT as SUPERVISOR_PORT


class Environment:
    def recovered(self, timeout: float = 60, incident_id: str | None = None) -> bool:
        """Return true once *this* incident has a resolution event.

        Do not inspect only ``events[-1]``: the watcher can emit a new alert for
        another symptom after an incident has already been resolved. That used
        to make a successful remediation score as ``recovered=False``.
        """
        end = time.time() + timeout
        while time.time() < end:
            events = read_events()
            for event in events:
                if event.get("type") != "incident_resolved":
                    continue
                if incident_id is None or event.get("incident_id") == incident_id:
                    return True
            time.sleep(2)
        return False


@contextmanager
def live_system(rps: float = 3, warmup: float = 20):
    injector.reset_all()
    procs = [
        spawn(["-m", "target_app.supervisor"]),
        spawn(["-m", "chaos.receiver_stub"]),
        spawn(["traffic.py", "--rps", str(rps)]),
        spawn(["-m", "chaos.watcher", "--interval", "3", "--grace", "5", "--clear-polls", "2"]),
    ]
    time.sleep(4)
    print("   supervisor:", "up" if port_open(SUPERVISOR_PORT) else
          "NOT RUNNING -> restarts by the agent may not survive on Windows", flush=True)
    try:
        yield Environment()
    finally:
        for p in procs:
            p.terminate()
        injector.reset_all()


def trigger_incident(scenario_id: str, warmup: float = 20, alert_timeout: float = 120) -> dict | None:
    """Reset to a healthy baseline, inject the fault, and return the watcher's incident alert."""
    print("   resetting system...", flush=True)
    injector.reset_all()
    RECEIVED.unlink(missing_ok=True) 
    print(f"   waiting for a healthy baseline (+{warmup:.0f}s warm-up)...", flush=True)
    settle(warmup)
    RECEIVED.unlink(missing_ok=True)
    injector.inject(scenario_id, reset=False)
    print(f"   fault injected; waiting up to {alert_timeout:.0f}s for the watcher's alert...", flush=True)
    end = time.time() + alert_timeout
    while time.time() < end:
        for e in read_events():
            if e["type"] in ("incident_opened", "incident_update"): 
                return e
        time.sleep(1)
    log = RUNTIME_DIR / "alerts.jsonl"
    print("   NO ALERT. reset flag left over:", RESET_FLAG.exists(),
          "| watcher wrote", sum(1 for _ in open(log)) if log.exists() else 0, "alert lines",
          "| baseline healthy now:", healthy_now(), flush=True)
    return None


def snapshot() -> dict:
    """Health status of every service right now (for diagnosing a run that did not recover)."""
    out = {}
    for name, port in SERVICES.items():
        try:
            out[name] = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).json()["status"]
        except Exception:  
            out[name] = "down"
    return out


def healthy_now() -> bool:
    from chaos.selftest import healthy_baseline
    return healthy_baseline()
