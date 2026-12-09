from __future__ import annotations

import threading
import time
from collections import Counter, deque

import psutil


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(round(p * (len(sorted_vals) - 1))))
    return round(sorted_vals[idx], 1)


class Metrics:
    def __init__(self, service: str):
        self.service = service
        self.started = time.time()
        self.total = 0
        self.total_5xx = 0
        self.inflight = 0
        self._events: deque[tuple[float, float, int]] = deque(maxlen=5000)
        self._lock = threading.Lock()
        self._proc = psutil.Process()
        self._proc.cpu_percent(None)

    def record(self, latency_ms: float, status: int) -> None:
        with self._lock:
            self._events.append((time.time(), latency_ms, status))
            self.total += 1
            if status >= 500:
                self.total_5xx += 1

    def snapshot(self, window_s: int = 60, extra: dict | None = None) -> dict:
        cutoff = time.time() - window_s
        with self._lock:
            recent = [e for e in self._events if e[0] >= cutoff]
        lats = sorted(e[1] for e in recent)
        n = len(recent)
        errs = sum(1 for e in recent if e[2] >= 500)
        mem = self._proc.memory_info().rss / (1024 * 1024)
        try:
            uss = self._proc.memory_full_info().uss / (1024 * 1024)
        except Exception:
            uss = mem
        snap = {
            "service": self.service,
            "uptime_s": round(time.time() - self.started, 1),
            "window_s": window_s,
            "requests_in_window": n,
            "rps": round(n / window_s, 2),
            "errors_5xx_in_window": errs,
            "error_rate": round(errs / n, 3) if n else 0.0,
            "latency_ms": {
                "avg": round(sum(lats) / n, 1) if n else 0.0,
                "p50": _pct(lats, 0.50),
                "p95": _pct(lats, 0.95),
                "max": round(lats[-1], 1) if lats else 0.0,
            },
            "status_codes": dict(Counter(str(e[2]) for e in recent)),
            "inflight": self.inflight,
            "totals": {"requests": self.total, "errors_5xx": self.total_5xx},
            "process": {
                "pid": self._proc.pid,
                "memory_mb": round(uss, 1),
                "memory_rss_mb": round(mem, 1),
                "cpu_percent": self._proc.cpu_percent(None),
                "threads": self._proc.num_threads(),
            },
        }
        if extra:
            snap.update(extra)
        return snap
