from __future__ import annotations

import random
import time

from .config import get_faults

_held_memory: list[bytearray] = []  
_held_bytes = 0
LEAK_CAP_MB = 500  

_ERRORS = [
    "unexpected internal error",
    "failed to process request",
    "upstream returned an invalid response",
]


def apply_faults(service: str) -> None:
    global _held_bytes
    f = get_faults(service)
    ms = f.get("latency_ms", 0)
    if ms:
        time.sleep(ms / 1000)
    mb = f.get("leak_mb_per_request", 0)
    if mb and mb > 0 and _held_bytes < LEAK_CAP_MB * 1024 * 1024:
        chunk = bytearray(b"x") * int(mb * 1024 * 1024)
        _held_memory.append(chunk)
        _held_bytes += len(chunk)
    rate = f.get("error_rate", 0)
    if rate and random.random() < rate:
        raise RuntimeError(random.choice(_ERRORS))
