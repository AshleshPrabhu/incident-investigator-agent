from __future__ import annotations
import copy
import json
import os
import threading
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = ROOT / "runtime"
LOG_DIR = ROOT / "logs"
RUNTIME_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)
load_dotenv(ROOT / ".env")

SERVICES = {"api": 8000, "orders": 8001, "payments": 8002, "worker": 8003}

DEFAULT_CONFIG = {
    "api": {"orders_url": "http://127.0.0.1:8001", "orders_timeout_s": 5.0},
    "orders": {
        "payments_url": "http://127.0.0.1:8002",
        "payments_timeout_s": 3.0,
        "db_pool_max": 5,
        "db_pool_timeout_s": 3.0,  
    },
    "payments": {"db_pool_max": 5, "db_pool_timeout_s": 3.0, "decline_rate": 0.02},
    "worker": {
        "poll_interval_s": 2.0,
        "batch_size": 20,
        "db_pool_max": 2,
        "db_pool_timeout_s": 3.0,
    },
    "db": {"url_override": None}, 
}

DEFAULT_FAULTS = {
    s: {"latency_ms": 0, "error_rate": 0.0, "leak_mb_per_request": 0.0, "db_slow_ms": 0}
    for s in SERVICES
}


class HotJSON:
    """JSON file that is re-read whenever its mtime changes (cheap stat per call)."""

    def __init__(self, path: Path, defaults: dict):
        self.path = path
        self.defaults = defaults
        self._data = copy.deepcopy(defaults)
        self._mtime: int | None = None
        self._lock = threading.Lock()
        if not path.exists():
            self.write(defaults)

    def write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self) -> dict:
        try:
            mtime = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            self.write(self.defaults)
            mtime = self.path.stat().st_mtime_ns
        if mtime != self._mtime:
            with self._lock:
                try:
                    self._data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._mtime = mtime
                except (json.JSONDecodeError, OSError):
                    pass  
        return self._data


_config = HotJSON(RUNTIME_DIR / "config.json", DEFAULT_CONFIG)
_faults = HotJSON(RUNTIME_DIR / "faults.json", DEFAULT_FAULTS)


def get_section(name: str) -> dict:
    return {**DEFAULT_CONFIG.get(name, {}), **_config.get().get(name, {})}


def get_faults(service: str) -> dict:
    return {**DEFAULT_FAULTS.get(service, {}), **_faults.get().get(service, {})}
