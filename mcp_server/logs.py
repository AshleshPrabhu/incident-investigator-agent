from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from target_app.common.config import LOG_DIR, SERVICES

LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}
MAX_READ_BYTES = 3_000_000
SKIP = {"ts", "level", "service", "request_id", "msg"}
VOLATILE = {"order_id", "latency_ms", "amount_cents", "count", "pid"}
MAX_LINE = 230


def valid_service(name: str) -> str:
    if name not in SERVICES:
        raise ValueError(f"unknown service '{name}'. Valid services: {', '.join(SERVICES)}")
    return name


def valid_level(level: str) -> str:
    level = level.lower()
    if level not in LEVELS:
        raise ValueError(f"unknown level '{level}'. Use one of: {', '.join(LEVELS)}")
    return level


def since_iso(minutes: float | None) -> str | None:
    if not minutes:
        return None
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return t.isoformat(timespec="milliseconds")


def _tail_lines(path, max_bytes: int = MAX_READ_BYTES) -> list[str]:
    if not path.exists():
        return []
    size = path.stat().st_size
    with open(path, "rb") as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            f.readline()
        data = f.read()
    return data.decode("utf-8", errors="replace").splitlines()


def records(service: str, since: str | None = None, min_level: str = "debug") -> list[dict]:
    floor = LEVELS[min_level]
    out = []
    for line in _tail_lines(LOG_DIR / f"{service}.log"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if since and r.get("ts", "") < since:
            continue
        if LEVELS.get(str(r.get("level", "INFO")).lower(), 20) < floor:
            continue
        out.append(r)
    return out


def norm_path(p: str | None) -> str | None:
    return re.sub(r"/ord_[0-9a-f]+", "/{id}", p) if p else p


def fmt(r: dict, with_service: bool = False) -> str:
    parts = [r.get("ts", "")[11:19], str(r.get("level", ""))[:5].ljust(5)]
    if with_service:
        parts.append(r.get("service", "?"))
    rid = r.get("request_id", "-")
    if rid and rid != "-":
        parts.append(f"rid={rid[:8]}")
    if r.get("msg") == "request completed":
        parts.append(f"{r.get('method', '')} {r.get('path', '')} {r.get('status', '')} {r.get('latency_ms', '')}ms")
        if r.get("error"):
            parts.append(f'err="{r["error"]}"')
    else:
        parts.append(str(r.get("msg", "")))
        extras = " ".join(f"{k}={v}" for k, v in r.items() if k not in SKIP)
        if extras:
            parts.append(extras)
    return " ".join(parts)[:MAX_LINE]


def _shape(r: dict) -> tuple:
    return (r.get("level"), r.get("msg"), r.get("method"), norm_path(r.get("path")),
            r.get("status"), r.get("error"),
            tuple(sorted((k, str(v)) for k, v in r.items() if k not in SKIP | VOLATILE and k not in ("method", "path", "status", "error"))))


def collapse(recs: list[dict], with_service: bool = False) -> list[str]:
    """Collapse runs of near-identical consecutive records into one line + a count."""
    lines: list[str] = []
    i = 0
    while i < len(recs):
        j = i
        while j + 1 < len(recs) and _shape(recs[j + 1]) == _shape(recs[i]):
            j += 1
        lines.append(fmt(recs[i], with_service))
        if j > i:
            lines.append(f"         ... +{j - i} similar (last at {recs[j].get('ts', '')[11:19]})")
        i = j + 1
    return lines


def group_key(r: dict) -> tuple:
    return (r.get("service"), r.get("level"), r.get("msg"), r.get("method"), norm_path(r.get("path")),
            r.get("status"), r.get("error"),
            tuple(sorted((k, str(v)) for k, v in r.items() if k not in SKIP | VOLATILE and k not in ("method", "path", "status", "error"))))


def summarize(recs: list[dict], top: int = 12) -> list[str]:
    groups: dict[tuple, list[dict]] = {}
    for r in recs:
        groups.setdefault(group_key(r), []).append(r)
    ranked = sorted(groups.values(), key=len, reverse=True)[:top]
    lines = []
    for g in ranked:
        f = g[0]
        desc = f.get("msg", "")
        if desc == "request completed":
            desc = f"{f.get('method', '')} {norm_path(f.get('path'))} -> {f.get('status')}"
            if f.get("error"):
                desc += f' err="{f["error"]}"'
        else:
            extras = " ".join(f"{k}={v}" for k, v in f.items() if k not in SKIP | VOLATILE)
            desc += f" {extras}" if extras else ""
        lats = sorted(r["latency_ms"] for r in g if isinstance(r.get("latency_ms"), (int, float)))
        def _t(ms: float) -> str:
            return f"{ms:.0f}ms" if ms < 1000 else f"{ms / 1000:.1f}s"
        lat = f" latency p50={_t(lats[len(lats) // 2])} max={_t(lats[-1])}" if lats else ""
        lines.append(f"[{str(f.get('level'))[:5]}] {f.get('service')} x{len(g)} " f"({g[0]['ts'][11:19]}-{g[-1]['ts'][11:19]}) {desc}{lat} e.g. rid={f.get('request_id', '-')[:8]}")
    return lines


def process_output(service: str, lines: int) -> list[str]:
    raw = _tail_lines(LOG_DIR / f"{service}.stdout.log", max_bytes=200_000)
    return [ln[:MAX_LINE] for ln in raw[-lines:]]
