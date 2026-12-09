from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from target_app import process_manager as pm
import httpx

from target_app.common.config import ROOT, RUNTIME_DIR, SERVICES

from . import injector, remediation

RECEIVED = RUNTIME_DIR / "received_alerts.jsonl"


def read_events() -> list[dict]:
    if not RECEIVED.exists():
        return []
    return [json.loads(l) for l in RECEIVED.read_text().splitlines() if l.strip()]


def wait_for(kind: str, timeout: float, after: int = 0):
    end = time.time() + timeout
    while time.time() < end:
        for e in read_events()[after:]:
            if e["type"] == kind:
                return e
        time.sleep(1)
    return None


def healthy_baseline() -> bool:
    try:
        return all(httpx.get(f"http://127.0.0.1:{p}/health", timeout=3).json()["status"] == "ok" for p in SERVICES.values())
    except (httpx.HTTPError, ValueError, KeyError):
        return False


def settle(warmup: float, timeout: float = 120) -> None:
    end = time.time() + timeout
    while time.time() < end:
        ev = read_events()
        incident_open = bool(ev) and ev[-1]["type"] != "incident_resolved"
        if healthy_baseline() and not incident_open:
            break
        time.sleep(2)
    time.sleep(warmup) 


def diagnose() -> None:
    print("   --- diagnostics ---")
    for r in injector.load_active():
        print(f"   still active: {r['role']:10} {r['type']:13} {r['service']} clears_on={r['clears_on']}")
    for name, port in SERVICES.items():
        try:
            h = httpx.get(f"http://127.0.0.1:{port}/health", timeout=3).json()
            m = httpx.get(f"http://127.0.0.1:{port}/metrics", params={"window": 20}, timeout=3).json()
            pool = m.get("db_pool") or {}
            print(f"   {name:9} health={h['status']:9} err={m['error_rate']:.0%} "
                  f"p95={m['latency_ms']['p95']:.0f}ms codes={m['status_codes']} "
                  f"pool_avail={pool.get('pool_available')}/{pool.get('pool_max')} "
                  f"waiting={pool.get('requests_waiting')}")
        except (httpx.HTTPError, ValueError):
            print(f"   {name:9} NOT RESPONDING")
    ev = read_events()
    print(f"   last watcher event: {ev[-1]['type'] if ev else 'none'}")


def spawn(args: list[str]) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, *args], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply_fix(step: dict, service_hint: str | None) -> None:
    action = step["action"]
    if action == "restart_service":
        remediation.restart_service(step["service"], actor="selftest")
    elif action == "rollback":
        remediation.rollback(step["service"], actor="selftest")
    elif action == "escalate":
        remediation.restart_service(service_hint, actor="selftest")


def run_one(sc: dict, alert_timeout: float, resolve_timeout: float, warmup: float) -> dict:
    injector.reset_all()
    settle(warmup)
    RECEIVED.unlink(missing_ok=True)
    injector.inject(sc["id"], reset=False)
    t0 = time.time()
    opened = wait_for("incident_opened", alert_timeout)
    res = {"id": sc["id"], "name": sc["name"], "detected": opened is not None,
           "alerts": sorted({f"{a['service']}:{a['rule']}" for a in opened["alerts"]}) if opened else [],
           "t_alert": round(time.time() - t0) if opened else None}
    if not opened:
        diagnose()
        return res
    seen = len(read_events())
    hint = sc["ground_truth"]["root_causes"][0]["service"]
    for step in sc["ground_truth"]["correct_fix"]:
        apply_fix(step, hint)
    needs_human = sc["ground_truth"]["correct_fix"][0]["action"] == "escalate"
    resolved = wait_for("incident_resolved", resolve_timeout if not needs_human else 25, after=seen)
    res["resolved"] = resolved is not None
    res["expected_resolved"] = not needs_human
    res["ok"] = res["detected"] and (res["resolved"] == res["expected_resolved"])
    if not res["ok"]:
        diagnose()
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--rps", type=float, default=3)
    ap.add_argument("--warmup", type=float, default=20)
    ap.add_argument("--alert-timeout", type=float, default=120)
    ap.add_argument("--resolve-timeout", type=float, default=90)
    a = ap.parse_args()
    scenarios = [s for s in injector.load_scenarios() if not a.ids or s["id"] in a.ids]

    injector.reset_all()
    procs = [spawn(["-m", "chaos.receiver_stub"]),
             spawn(["traffic.py", "--rps", str(a.rps)]),
             spawn(["-m", "chaos.watcher", "--interval", "3", "--grace", "5", "--clear-polls", "2"])]
    time.sleep(4)
    results = []
    try:
        for sc in scenarios:
            print(f"== {sc['id']} {sc['name']} ...", flush=True)
            r = run_one(sc, a.alert_timeout, a.resolve_timeout, a.warmup)
            results.append(r)
            print(f"   detected={r['detected']} in {r['t_alert']}s alerts={r['alerts']}\n"
                  f"   resolved_after_fix={r.get('resolved')} (expected {r.get('expected_resolved')})"
                  f"  -> {'PASS' if r.get('ok') else 'FAIL'}", flush=True)
    finally:
        for p in procs:
            p.terminate()
        injector.reset_all()
    print("\nSUMMARY:", sum(1 for r in results if r.get("ok")), "/", len(results), "passed")


if __name__ == "__main__":
    main()
