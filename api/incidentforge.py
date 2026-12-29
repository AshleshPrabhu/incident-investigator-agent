from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from bench.environment import live_system
from chaos import injector
from chaos.selftest import RECEIVED, read_events, settle, wait_for

router = APIRouter(tags=["incidentforge"])

ALLOWED_SERVICES = {"api", "orders", "payments", "worker"}
ALLOWED_FAILURES = {"crash", "timeout", "memory_leak", "bad_deploy", "db_slow"}
EVENT_TIMEOUT_SECONDS = 120
APPROVAL_TIMEOUT_SECONDS = 180


class ScenarioRequest(BaseModel):
    scenario_id: str | None = None
    failure_type: str = Field(default="crash")
    target_service: str = Field(default="payments")
    error_rate: float = Field(default=0.62, ge=0, le=1)
    latency_ms: int = Field(default=3000, ge=0, le=30000)
    db_pool_size: int = Field(default=5, ge=1, le=100)
    deployment: str = Field(default="v2.14.2", min_length=1, max_length=64)
    duration: str = Field(default="10 min", min_length=1, max_length=32)


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject", "more_evidence"]


class ControlRequest(BaseModel):
    action: Literal["pause", "resume", "stop"]


@dataclass
class RunSession:
    run_id: str
    scenario: dict[str, Any]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "starting"
    step: int = 0
    state: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    _waiters: list[asyncio.Event] = field(default_factory=list)
    approval_future: asyncio.Future[str] | None = None
    approval_count: int = 0
    task: asyncio.Task[Any] | None = None
    stop_requested: bool = False
    paused: bool = False

    def _notify(self) -> None:
        for waiter in self._waiters:
            waiter.set()

    def emit_nowait(self, event_type: str, payload: dict[str, Any] | None = None, step: int | None = None) -> None:
        if step is not None:
            self.step = step
        self.events.append({
            "type": event_type,
            "ts": datetime.now(timezone.utc).isoformat(),
            "step": self.step,
            "payload": payload or {},
        })
        self._notify()

    def finish(self) -> None:
        self.done = True
        self._notify()


runs: dict[str, RunSession] = {}


def _validate_target(request: ScenarioRequest) -> None:
    if request.target_service not in ALLOWED_SERVICES:
        raise HTTPException(status_code=422, detail=f"Unknown service: {request.target_service}")
    if request.failure_type not in ALLOWED_FAILURES:
        raise HTTPException(status_code=422, detail=f"Unknown failure type: {request.failure_type}")


def _faults_from_request(request: ScenarioRequest) -> list[dict[str, Any]]:
    service = request.target_service
    kind = request.failure_type
    faults: list[dict[str, Any]] = []
    if kind == "crash":
        faults.append({"type": "crash", "service": service, "clears_on": "restart"})
    elif kind == "timeout":
        faults.append({"type": "latency", "service": service, "ms": request.latency_ms, "clears_on": "restart"})
    elif kind == "memory_leak":
        faults.append({"type": "memory_leak", "service": service, "mb": 2, "clears_on": "restart"})
    elif kind == "db_slow":
        faults.append({"type": "db_slow", "service": service, "ms": request.latency_ms, "clears_on": "never"})
    elif kind == "bad_deploy":
        faults.append({"type": "error_rate", "service": service, "rate": request.error_rate, "clears_on": "rollback"})
        faults.append({"type": "deploy_event", "service": service, "summary": f"{service} {request.deployment}: custom sandbox deployment", "actor": "scenario-builder", "minutes_before": 5})
    else:
        raise HTTPException(status_code=422, detail=f"Unsupported failure type: {kind}")

    if request.db_pool_size != 5:
        faults.append({"type": "config_change", "section": service, "service": service, "key": "db_pool_max", "value": request.db_pool_size, "note": f"{service}: custom database pool size", "clears_on": "restart"})
    return faults[:4]


def _custom_scenario(request: ScenarioRequest) -> dict[str, Any]:
    return {
        "id": request.scenario_id or f"CUSTOM-{uuid.uuid4().hex[:8]}",
        "name": f"custom_{request.failure_type}_{request.target_service}",
        "faults": _faults_from_request(request),
        "metadata": {
            "deployment": request.deployment,
            "observation_duration": request.duration,
            "db_pool_size": request.db_pool_size,
        },
        "ground_truth": {},
    }


def _preview(request: ScenarioRequest) -> dict[str, Any]:
    availability = max(0, min(100, round(100 - request.error_rate * 100)))
    latency = request.latency_ms
    warning = f"This configuration may cause {request.target_service} requests to fail under normal traffic."
    if request.failure_type == "crash":
        warning = f"Stopping {request.target_service} will create downstream failures until remediation is approved."
    return {
        "projected": {
            "payments_availability": availability if request.target_service == "payments" else 92,
            "orders_error_rate": round(request.error_rate * 100) if request.target_service == "orders" else 18,
            "api_p95_latency_ms": latency if request.target_service in {"api", "orders", "payments"} else 142,
            "db_pool_max": request.db_pool_size,
            "observation_duration": request.duration,
        },
        "warning": warning,
        "diff": {
            f"{request.target_service}.failure_type": {
                "before": "healthy",
                "after": request.failure_type,
            },
            f"{request.target_service}.latency_ms": {
                "before": 142,
                "after": latency,
            },
            "scenario.deployment": {
                "before": "baseline",
                "after": request.deployment,
            },
        },
    }


async def _wait_for_alert(timeout: float) -> dict[str, Any] | None:
    # wait_for is synchronous because it polls the runtime JSONL file.
    return await asyncio.to_thread(wait_for, "incident_opened", timeout)


async def _run_session(session: RunSession) -> None:
    from agent.run_multi import run_incident

    context = live_system(rps=3)
    await asyncio.to_thread(context.__enter__)
    try:
        session.status = "starting"
        session.emit_nowait("sandbox_started", {"run_id": session.run_id}, 1)
        await asyncio.to_thread(settle, 20)
        RECEIVED.unlink(missing_ok=True)
        await asyncio.to_thread(injector.inject_custom, session.scenario, False)
        session.status = "investigating"
        session.emit_nowait("fault_injected", {"scenario": session.scenario["id"]}, 1)

        payload = await _wait_for_alert(EVENT_TIMEOUT_SECONDS)
        if payload is None:
            session.status = "failed"
            session.emit_nowait("run_failed", {"reason": "watcher did not emit an incident alert"}, 2)
            return

        session.emit_nowait("alert_detected", {"incident_id": payload.get("incident_id"), "alerts": payload.get("alerts", [])}, 2)

        async def decide(interrupt_value: dict[str, Any]) -> str:
            if session.approval_future and not session.approval_future.done():
                session.approval_future.cancel()
            session.approval_future = asyncio.get_running_loop().create_future()
            session.approval_count += 1
            session.emit_nowait("approval_required", {**interrupt_value, "approval_number": session.approval_count}, 9)
            try:
                return await asyncio.wait_for(session.approval_future, timeout=APPROVAL_TIMEOUT_SECONDS)
            except TimeoutError as exc:
                raise TimeoutError(f"approval timed out after {APPROVAL_TIMEOUT_SECONDS}s") from exc

        def on_step(chunk: dict[str, Any]) -> None:
            _emit_graph_update(session, chunk)

        try:
            session.state = await run_incident(payload, decide, on_step=on_step, thread_id=session.run_id)
        except Exception as exc:  # provider and graph errors are shown in the UI, not swallowed
            text = str(exc)
            if "daily limit" in text.lower() or "rate limit" in text.lower() or "ProviderUnavailable" in text:
                session.status = "provider_limit"
                session.emit_nowait("provider_limit", {"message": text, "retryable": False}, session.step)
            else:
                session.status = "failed"
                session.emit_nowait("run_failed", {"message": text}, session.step)
            return

        session.status = "completed"
        recovered = bool(session.state.get("recovered"))
        session.emit_nowait("recovery_validated", {"recovered": recovered, "problems": session.state.get("recovery", {}).get("problems", [])}, 11)
        session.emit_nowait("run_completed", {"resolved": bool(session.state.get("report", {}).get("resolved")), "report": session.state.get("report")}, 12)
    except asyncio.CancelledError:
        session.status = "stopped"
        session.emit_nowait("run_stopped", {"reason": "stopped by operator"}, session.step)
        raise
    finally:
        # Cancellation must not interrupt cleanup of the sandbox processes.
        with contextlib.suppress(Exception):
            await asyncio.shield(asyncio.to_thread(context.__exit__, None, None, None))
        session.finish()


def _emit_graph_update(session: RunSession, chunk: dict[str, Any]) -> None:
    for node, update in chunk.items():
        if not update:
            continue
        for message in update.get("messages", []) if isinstance(update, dict) else []:
            for tool_call in getattr(message, "tool_calls", None) or []:
                session.emit_nowait("tool_call", {
                    "node": node,
                    "name": tool_call.get("name", "unknown"),
                    "args": tool_call.get("args", {}),
                }, session.step)
        for trace_line in update.get("tool_trace", []) if isinstance(update, dict) else []:
            if trace_line and not trace_line.startswith("(no tool calls"):
                session.emit_nowait("tool_call", {
                    "node": node,
                    "raw": str(trace_line).lstrip("- "),
                }, session.step)
        if node == "alert_router":
            session.emit_nowait("router_completed", {"decision": update.get("decision", {})}, 3)
        elif node.endswith("_investigator"):
            findings = update.get("findings", [])
            session.emit_nowait("investigator_completed", {"investigator": node.removesuffix("_investigator"), "findings": findings}, 4)
        elif node == "synthesizer":
            session.emit_nowait("synthesis_completed", {"hypotheses": update.get("hypotheses", [])}, 7)
        elif node == "verifier":
            session.emit_nowait("verification_completed", {"verdict": update.get("verdict", {})}, 8)
        elif node == "proposer":
            session.emit_nowait("proposal_created", {"proposal": update.get("proposal", {})}, 9)
        elif node == "approval":
            session.emit_nowait("approval_recorded", {"approved": update.get("approved", False)}, 10)
        elif node == "executor":
            session.emit_nowait("action_executed", {"executed": update.get("executed", [])}, 10)
        elif node == "recovery_check":
            session.emit_nowait("recovery_check", {"recovered": update.get("recovered"), "recovery": update.get("recovery", {})}, 11)
        elif node == "final_report":
            session.emit_nowait("final_report", {"report": update.get("report")}, 12)


@router.get("/health")
async def health() -> dict[str, Any]:
    configured = bool(os.getenv("GROQ_API_KEY"))
    return {
        "mode": "sandbox",
        "provider": "groq",
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        "provider_status": "configured" if configured else "missing_key",
        "requests_used": None,
        "tokens_used": None,
        "retry_count": 0,
        "backoff_seconds": 0,
        "stopped_by_rate_limit": False,
        "remaining_budget": None,
        "remaining_budget_source": "not_reported",
    }


@router.post("/scenarios/preview")
async def preview_scenario(request: ScenarioRequest) -> dict[str, Any]:
    _validate_target(request)
    return _preview(request)


@router.post("/runs", status_code=202)
async def create_run(request: ScenarioRequest) -> dict[str, Any]:
    _validate_target(request)
    if any(existing.task is not None and not existing.task.done() for existing in runs.values()):
        raise HTTPException(status_code=409, detail="A run is already in progress")
    scenario = _custom_scenario(request)
    run_id = f"run_{uuid.uuid4().hex[:8]}"
    session = RunSession(run_id=run_id, scenario=scenario)
    runs[run_id] = session
    session.task = asyncio.create_task(_run_session(session))
    return {"run_id": run_id, "status": session.status, "mode": "sandbox"}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str) -> StreamingResponse:
    session = runs.get(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown run")

    async def stream():
        index = 0
        waiter = asyncio.Event()
        session._waiters.append(waiter)
        try:
            while True:
                while index < len(session.events):
                    event = session.events[index]
                    index += 1
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                if session.done:
                    break
                waiter.clear()
                if index < len(session.events) or session.done:
                    continue
                await waiter.wait()
        finally:
            if waiter in session._waiters:
                session._waiters.remove(waiter)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})


@router.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    session = runs.get(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return {
        "run_id": session.run_id,
        "status": session.status,
        "scenario": session.scenario,
        "step": session.step,
        "state": session.state,
    }


@router.post("/runs/{run_id}/approval")
async def approve_run(run_id: str, request: ApprovalRequest) -> dict[str, Any]:
    session = runs.get(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    if session.approval_future is None or session.approval_future.done():
        raise HTTPException(status_code=409, detail="No approval is currently pending")
    value = "yes" if request.decision == "approve" else "no"
    session.approval_future.set_result(value)
    return {"run_id": run_id, "accepted": True, "decision": request.decision, "status": "resuming"}


@router.post("/runs/{run_id}/control")
async def control_run(run_id: str, request: ControlRequest) -> dict[str, Any]:
    session = runs.get(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    if request.action == "stop":
        session.stop_requested = True
        if session.approval_future and not session.approval_future.done():
            session.approval_future.set_result("no")
        if session.task and not session.task.done():
            session.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await session.task
        session.status = "stopped"
    elif request.action == "pause":
        session.paused = True
        session.status = "paused"
    else:
        session.paused = False
        session.status = "investigating"
    session.emit_nowait(f"run_{request.action}", {"action": request.action})
    return {"run_id": run_id, "status": session.status}


@router.get("/benchmarks")
async def benchmarks() -> dict[str, Any]:
    # Keep this endpoint read-only. The UI should consume saved benchmark artifacts,
    # not start an expensive benchmark run from a browser request.
    root = Path(__file__).resolve().parents[1] / "bench" / "results"
    scenarios: list[dict[str, Any]] = []
    aggregates: dict[str, Any] = {}
    if root.exists():
        for run_dir in sorted(path for path in root.iterdir() if path.is_dir()):
            summary_path = run_dir / "summary.json"
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
            except (OSError, json.JSONDecodeError):
                continue
            label = run_dir.name
            aggregates[label] = summary
            for result_path in sorted(run_dir.glob("S*.json")):
                try:
                    row = json.loads(result_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(row, dict):
                    scenarios.append({"label": label, **row})
    return {"aggregates": aggregates, "scenarios": scenarios}
