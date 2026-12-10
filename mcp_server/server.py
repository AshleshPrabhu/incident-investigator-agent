from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from chaos import remediation
from target_app import process_manager as pm
from target_app.common.config import DEFAULT_CONFIG, SERVICES, get_section
from target_app.common.deploylog import read_events

from . import approvals, logs

logging.getLogger("httpx").setLevel(logging.WARNING)
MAX_CHARS = 6000
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)

mcp = FastMCP(
    "incident-investigator-tools",
    instructions=(
        "Tools for investigating an incident in a small system: api -> orders -> payments -> Postgres, "
        "plus a background worker. Start with list_services and get_metrics, then summarize_logs. "
        "Symptoms often appear in a different service than the cause: follow requests with "
        "trace_request. Check read_deploy_log for recent changes. Write tools need human approval."
    ),
)


def cap(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars; narrow the query: shorter window, one service, higher level]"


def compact(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), default=str)


def _http(service: str, path: str, params: dict | None = None, timeout: float = 4.0):
    return httpx.get(f"http://127.0.0.1:{SERVICES[service]}{path}", params=params, timeout=timeout)


@mcp.tool(annotations=READ)
def list_services() -> str:
    """Overview of all services: running?, pid, port, health status and uptime. Use this first."""
    out = {}
    for name, st in pm.status().items():
        row = {"process_running": st["running"], "port_open": st["port_open"]}
        try:
            h = _http(name, "/health", timeout=3).json()
            row.update(health=h.get("status"), uptime_s=h.get("uptime_s"), checks=h.get("checks"))
        except (httpx.HTTPError, ValueError):
            row["health"] = "not_responding"
        out[name] = row
    return compact(out)


@mcp.tool(annotations=READ)
def health_check(service: str) -> str:
    """Health of one service, with the checks behind it (db, downstream services).
    Note: health can be 'ok' while requests are slow, so also use get_metrics."""
    logs.valid_service(service)
    try:
        return compact(_http(service, "/health", timeout=3).json())
    except (httpx.HTTPError, ValueError) as exc:
        return compact({"service": service, "status": "not_responding", "error": type(exc).__name__})


@mcp.tool(annotations=READ)
def get_metrics(service: str, window_s: int = 20) -> str:
    """Request rate, 5xx error rate, latency (avg/p50/p95/max), status codes, memory, CPU, threads,
    db pool state (pool_available, requests_waiting) and worker queue depth, over the last window_s seconds
    (5-300). Use a short window (20) to see the present, a longer one (120) to see a trend."""
    logs.valid_service(service)
    window_s = max(5, min(int(window_s), 300))
    try:
        m = _http(service, "/metrics", params={"window": window_s}).json()
    except (httpx.HTTPError, ValueError) as exc:
        return compact({"service": service, "error": f"not responding ({type(exc).__name__})"})
    keep = {k: m.get(k) for k in ("requests_in_window", "rps", "errors_5xx_in_window", "error_rate", "latency_ms", "status_codes", "inflight", "uptime_s")}
    keep.update(service=service, window_s=window_s)
    p = m.get("process", {})
    keep["memory_mb"] = p.get("memory_mb")
    keep["cpu_percent"] = p.get("cpu_percent")
    keep["threads"] = p.get("threads")
    for extra in ("db_pool", "worker"):
        if m.get(extra):
            keep[extra] = m[extra]
    return compact(keep)


@mcp.tool(annotations=READ)
def summarize_logs(service: str = "all", since_minutes: float = 5, min_level: str = "warning") -> str:
    """Best first look at logs: groups similar log lines and shows counts, time range, latency and an example
    request id. Defaults to warnings and errors in the last 5 minutes. service can be 'all'.
    Use the example rid with trace_request to follow one failing request across services."""
    min_level = logs.valid_level(min_level)
    names = list(SERVICES) if service == "all" else [logs.valid_service(service)]
    since = logs.since_iso(since_minutes)
    recs = [r for n in names for r in logs.records(n, since, min_level)]
    if not recs:
        return f"No {min_level}+ log lines in the last {since_minutes:g} min for {service}."
    recs.sort(key=lambda r: r["ts"])
    header = f"{len(recs)} {min_level}+ lines, last {since_minutes:g} min, services={service}"
    return cap(header + "\n" + "\n".join(logs.summarize(recs)))


@mcp.tool(annotations=READ)
def tail_logs(service: str, lines: int = 25, min_level: str = "info", source: str = "app") -> str:
    """Most recent log lines of one service (similar consecutive lines are collapsed).
    source='app' gives structured request logs; source='process' gives raw process output
    (startup lines and crash messages). lines is capped at 80."""
    logs.valid_service(service)
    min_level = logs.valid_level(min_level)
    lines = max(1, min(int(lines), 80))
    if source == "process":
        out = logs.process_output(service, lines)
        return cap("\n".join(out)) if out else f"No process output for {service}."
    recs = logs.records(service, min_level=min_level)[-lines:]
    return cap("\n".join(logs.collapse(recs))) if recs else f"No {min_level}+ log lines for {service}."


@mcp.tool(annotations=READ)
def search_logs(query: str, service: str = "all", since_minutes: float = 30, min_level: str = "debug",
                limit: int = 20) -> str:
    """Case-insensitive text search across logs (e.g. 'timed out', an order id, 'pool', a path).
    Returns the most recent matches (limit capped at 40) and the total match count."""
    min_level = logs.valid_level(min_level)
    names = list(SERVICES) if service == "all" else [logs.valid_service(service)]
    since = logs.since_iso(since_minutes)
    q = query.lower()
    hits = [r for n in names for r in logs.records(n, since, min_level) if q in json.dumps(r).lower()]
    hits.sort(key=lambda r: r["ts"])
    limit = max(1, min(int(limit), 40))
    if not hits:
        return f"No matches for '{query}'."
    body = "\n".join(logs.fmt(r, with_service=True) for r in hits[-limit:])
    return cap(f"{len(hits)} matches (showing latest {min(limit, len(hits))}):\n{body}")


@mcp.tool(annotations=READ)
def trace_request(request_id: str) -> str:
    """Follow one request across all services by request id (prefix of 6+ chars is fine).
    Shows each hop in time order, so you can see where it actually failed."""
    rid = request_id.strip().lower()
    if len(rid) < 6 or not re.fullmatch(r"[0-9a-f-]+", rid):
        raise ValueError("request_id must be at least 6 hex characters")
    hits = [r for n in SERVICES for r in logs.records(n) if str(r.get("request_id", "")).startswith(rid)]
    hits.sort(key=lambda r: r["ts"])
    if not hits:
        return f"No log lines for request {rid} (it may have rotated out of the logs)."
    return cap("\n".join(logs.fmt(r, with_service=True) for r in hits[:40]))


@mcp.tool(annotations=READ)
def read_deploy_log(limit: int = 12, service: str = "all") -> str:
    """Recent changes: deploys, config changes, restarts, rollbacks, with how long ago each happened.
    Always check this: incidents often start right after a change."""
    events = read_events(limit=200)
    if service != "all":
        events = [e for e in events if e["service"] == logs.valid_service(service)]
    now = datetime.now(timezone.utc)
    rows = []
    for e in events[-max(1, min(int(limit), 40)):]:
        age = (now - datetime.fromisoformat(e["ts"])).total_seconds() / 60
        age_s = f"{age:.0f}m ago" if age < 120 else f"{age / 60:.0f}h ago" if age < 2880 else f"{age / 1440:.0f}d ago"
        d = e.get("details") or {}
        change = f" [{d['setting']}: {d['old']} -> {d['new']}]" if "setting" in d else ""
        rows.append(f"{age_s:>8} {e['type']:<14} {e['service']:<9} by {e['actor']}: {e['summary']}{change}")
    return cap(f"now={now.strftime('%H:%M:%S')}Z\n" + "\n".join(rows)) if rows else "No matching changes."


@mcp.tool(annotations=READ)
def read_config(service: str = "all") -> str:
    """Current runtime settings (timeouts, db pool sizes, URLs). Passwords are redacted.
    Settings named db_pool_* and db.url_override only take effect when the service restarts."""
    sections = list(DEFAULT_CONFIG) if service == "all" else [service if service == "db" else logs.valid_service(service)]
    out = {}
    for s in sections:
        out[s] = {k: (re.sub(r"(://[^:/\s]+:)[^@\s]+@", r"\1***@", v) if isinstance(v, str) else v) for k, v in get_section(s).items()}
    return compact(out)


def _gate(action: str, service: str, approval_id: str) -> str | None:
    logs.valid_service(service)
    reason = approvals.consume(approval_id, action, service)
    if reason:
        return compact({"executed": False, "error": f"human approval required: {reason}", "hint": "Propose this action to the human and wait for approval; do not retry without an approval_id."})
    return None


@mcp.tool(annotations=WRITE)
def restart_service(service: str, approval_id: str) -> str:
    """Restart one service. REQUIRES approval_id from a human approval. Brief downtime.
    Does not undo bad config or a bad deploy (use rollback_change for those)."""
    if (denied := _gate("restart_service", service, approval_id)):
        return denied
    res = remediation.restart_service(service, actor="agent")
    return compact({"executed": True, **res, "health_now": health_check(service)})


@mcp.tool(annotations=WRITE)
def rollback_change(service: str, approval_id: str) -> str:
    """Roll back the most recent change (deploy/config) on one service. REQUIRES approval_id.
    If the result says restart_required, the service must be restarted (also needs approval)."""
    if (denied := _gate("rollback_change", service, approval_id)):
        return denied
    res = remediation.rollback(service, actor="agent")
    return compact({"executed": True, **res})


if __name__ == "__main__":
    mcp.run(transport="stdio")
