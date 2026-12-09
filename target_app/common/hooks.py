"""Runtime knobs the fault injector can turn (read from runtime/faults.json)."""
from __future__ import annotations

import random
import time

from .config import get_faults

_held_memory: list[bytearray] = [] 

_ERRORS = [
    "unexpected internal error",
    "failed to process request",
    "upstream returned an invalid response",
]


def apply_faults(service: str) -> None:
    f = get_faults(service)
    ms = f.get("latency_ms", 0)
    if ms:
        time.sleep(ms / 1000)
    mb = f.get("leak_mb_per_request", 0)
    if mb and mb > 0:
        _held_memory.append(bytearray(b"x") * int(mb * 1024 * 1024))
    rate = f.get("error_rate", 0)
    if rate and random.random() < rate:
        raise RuntimeError(random.choice(_ERRORS))
