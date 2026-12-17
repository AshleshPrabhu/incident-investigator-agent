from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from target_app import process_manager as pm
from target_app.common import config as cfg
from target_app.common.config import LOG_DIR, RUNTIME_DIR
from target_app.common.deploylog import append_event, clear_events

SCENARIO_FILE = Path(__file__).with_name("scenarios.yaml")
ACTIVE_FILE = RUNTIME_DIR / "active_faults.json" 
RESET_FLAG = RUNTIME_DIR / "reset_in_progress"
ORDER = ["payments", "orders", "worker", "api"]

KNOBS = {
    "latency": ("latency_ms", "ms"),
    "error_rate": ("error_rate", "rate"),
    "memory_leak": ("leak_mb_per_request", "mb"),
    "db_slow": ("db_slow_ms", "ms"),
}

SEED_HISTORY = [
    ("deploy", "worker", "worker v1.2.0: batch size now configurable", "ci-bot", 5760),
    ("config_change", "orders", "orders: raise payments timeout 2s -> 3s", "engineer", 4300),
    ("deploy", "api", "api v1.4.1: add request-id header", "ci-bot", 2880),
    ("deploy", "payments", "payments v2.1.0: add idempotency on charge", "ci-bot", 1440),
    ("deploy", "orders", "orders v3.0.2: fix rounding in order totals", "ci-bot", 540),
]


def load_scenarios() -> list[dict]:
    return yaml.safe_load(SCENARIO_FILE.read_text(encoding="utf-8"))


def get_scenario(sid: str) -> dict:
    for sc in load_scenarios():
        if sc["id"].lower() == sid.lower() or sc["name"] == sid:
            return sc
    raise KeyError(f"unknown scenario {sid!r}")


def load_active() -> list[dict]:
    try:
        return json.loads(ACTIVE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_active(records: list[dict]) -> None:
    ACTIVE_FILE.write_text(json.dumps(records, indent=2))


def active_root_causes() -> list[dict]:
    """Root-cause faults still unresolved (used later by the benchmark scorer)."""
    return [r for r in load_active() if r["role"] == "root_cause"]


def apply_fault(f: dict) -> dict:
    t = f["type"]
    if t in KNOBS:
        key, param = KNOBS[t]
        prev = cfg.get_faults(f["service"]).get(key, 0)
        cfg.update_faults(f["service"], **{key: f[param]})
        return {"key": key, "prev": prev}
    if t == "crash":
        pm.stop(f["service"], actor="harness")
        return {}
    if t == "deploy_event":
        append_event("deploy", f["service"], f["summary"], actor=f.get("actor", "ci-bot"), minutes_ago=f.get("minutes_before", 0))
        return {}
    if t == "config_change":
        prev = cfg.get_section(f["section"]).get(f["key"])
        cfg.update_config(f["section"], **{f["key"]: f["value"]})
        append_event("config_change", f.get("service", f["section"]), f["note"], details={"setting": f"{f['section']}.{f['key']}", "old": prev, "new": f["value"]}, actor=f.get("actor", "engineer"), minutes_ago=f.get("minutes_before", 0))
        if f.get("restart_service"):
            pm.restart(f["restart_service"], actor="engineer")
        return {"section": f["section"], "key": f["key"], "prev": prev}
    raise ValueError(f"unknown fault type {t!r}")


def undo_fault(f: dict, undo: dict, restart_after: bool = False) -> None:
    t = f["type"]
    if t in KNOBS:
        cfg.update_faults(f["service"], **{undo["key"]: undo["prev"]})
    elif t == "crash":
        if pm.pid_of(f["service"]) is None:
            pm.start(f["service"], actor="harness")
    elif t == "config_change":
        cfg.update_config(undo["section"], **{undo["key"]: undo["prev"]})
        if restart_after and f.get("restart_service"):
            pm.restart(f["restart_service"], actor="harness")


def reset_all(restart: bool = True) -> None:
    """Back to a clean, healthy baseline: defaults, empty logs, seeded history."""
    RESET_FLAG.write_text("1")
    try:
        for name in ORDER:
            pm.stop(name, actor="harness")
        for p in LOG_DIR.glob("*.log"):
            try:
                p.write_text("")
            except OSError:
                pass
        cfg.reset_runtime_files()
        clear_events()
        for etype, svc, summary, actor, mins in SEED_HISTORY:
            append_event(etype, svc, summary, actor=actor, minutes_ago=mins)
        ACTIVE_FILE.unlink(missing_ok=True)
        if restart:
            for name in ORDER:
                pm.start(name, actor="harness")
    finally:
        RESET_FLAG.unlink(missing_ok=True)


def inject(scenario_id: str, reset: bool = True) -> dict:
    sc = get_scenario(scenario_id)
    if reset:
        reset_all()
    records = []
    for role, key in (("noise", "noise"), ("context", "context"), ("root_cause", "faults")):
        for f in sc.get(key, []):
            undo = apply_fault(f)
            records.append({
                "scenario": sc["id"], "role": role, "type": f["type"],
                "service": f.get("service") or f.get("section"),
                "clears_on": f.get("clears_on", "never"),
                "params": f, "undo": undo,
            })
    save_active(records)
    return sc


def clear() -> None:
    """Undo every active fault (leaves services running with defaults)."""
    for r in load_active():
        undo_fault(r["params"], r["undo"], restart_after=True)
    ACTIVE_FILE.unlink(missing_ok=True)
    reset_all()


if __name__ == "__main__":
    print("use: python -m chaos.cli", file=sys.stderr)


CUSTOM_FAULT_TYPES = set(KNOBS) | {"crash", "config_change", "deploy_event"}


def inject_custom(scenario: dict, reset: bool = True) -> dict:
    """Apply a validated, ground-truth-free scenario in the sandbox."""
    if reset:
        reset_all()
    faults = scenario.get("faults") or []
    if not faults or len(faults) > 4:
        raise ValueError("custom scenarios must contain between 1 and 4 faults")

    records = []
    for fault in faults:
        service = fault.get("service") or fault.get("section")
        if service not in ORDER:
            raise ValueError(f"unknown service {service!r}")
        if fault.get("type") not in CUSTOM_FAULT_TYPES:
            raise ValueError(f"unsupported custom fault type {fault.get('type')!r}")
        undo = apply_fault(fault)
        records.append({
            "scenario": scenario.get("id", "custom"),
            "role": "root_cause",
            "type": fault["type"],
            "service": service,
            "clears_on": fault.get("clears_on", "never"),
            "params": fault,
            "undo": undo,
        })
    save_active(records)
    return {"id": scenario.get("id", "custom"), "name": scenario.get("name", "custom"), "faults": faults}
