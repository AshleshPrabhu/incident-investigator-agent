import asyncio
import hashlib
import json
import operator
import os
from typing import Annotated, List, Literal, Optional, TypedDict
import groq
from pydantic import BaseModel, Field

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import Send, interrupt

from agent.baseline_backend import (  
    SYSTEM_PROMPT, IncidentReport, ProviderUnavailable, RootCause, _as_text, _call_llm, _mcp, llm, read_tools, run_async,
)
from mcp_server import approvals

INVESTIGATOR_BUDGET = {"metrics": 4, "logs": 4, "changes": 3}  
VERIFIER_BUDGET = 2
MAX_FIX_ATTEMPTS = 2   
MAX_DECLINES = 2      
RECOVERY_WAIT_S = float(os.getenv("RECOVERY_WAIT_S", "30"))  
HEALTH_POLL_S = float(os.getenv("HEALTH_POLL_S", "4"))
ERROR_RATE_OK, P95_OK_MS, MEMORY_OK_MB, QUEUE_OK = 0.05, 3500, 300, 30

_read = {t.name: t for t in read_tools}
ROLE_TOOLS = {
    "metrics": ["list_services", "health_check", "get_metrics"],
    "logs": ["summarize_logs", "summary_logs", "tail_logs", "search_logs", "trace_request"],
    "changes": ["read_deploy_log", "read_config"],
    "verifier": [n for n in _read if n != "summary_logs"],
}


def tools_for(role: str):
    return [_read[n] for n in ROLE_TOOLS[role] if n in _read]


SERVICE = Literal["api", "orders", "payments", "worker"]
CATEGORY = RootCause.model_fields["category"].annotation
CATEGORY_HELP = RootCause.model_fields["category"].description


class Finding(BaseModel):
    summary: str = Field(..., description="2-3 sentences: what looks abnormal and what looks healthy.")
    evidence: List[str] = Field(...,
                                description="Up to 5 short facts with numbers, each naming its service.")
    suspects: List[str] = Field(...,
                                description="Services that look abnormal ON THEIR OWN (not merely victims of another service).")


class Hypothesis(BaseModel):
    service: SERVICE = Field(..., description="Where the problem ORIGINATES, not a service that only shows symptoms.")
    category: CATEGORY = Field(..., description=CATEGORY_HELP)
    confidence: float = Field(..., description="0 to 1")
    evidence: str


class Synthesis(BaseModel):
    hypotheses: List[Hypothesis] = Field(
        ..., description="Independent root causes, most likely first. Usually one; more only if the evidence shows separate problems.")


class Verdict(BaseModel):
    confident: bool
    reason: str
    investigate_more: List[Literal["metrics", "logs", "changes"]] = Field(
        ..., description="Only when not confident: which investigators should look again.")
    extra_focus: List[SERVICE] = Field(..., description="Only when not confident: services to look at.")


class Proposal(BaseModel):
    action: Literal["restart_service", "rollback_change", "escalate"]
    service: Optional[SERVICE] = Field(..., description="Required for restart_service and rollback_change; null only for escalate.")
    reason: str


llm_lock = asyncio.Lock()
_bound, _structured = {}, {}


async def llm_step(role: str, messages: list) -> AIMessage:
    if role not in _bound:
        _bound[role] = llm.bind_tools(tools_for(role))
    try:
        async with llm_lock:
            return await _call_llm(_bound[role], messages)
    except groq.BadRequestError as exc:
        if "tool_use_failed" not in str(exc):
            raise 
        return AIMessage(content="Done checking.")


STRUCTURED_TRIES = 3


async def llm_structured(cls, messages: list):
    """Structured output with retries. Returns (parsed or None, usage message)."""
    if cls not in _structured:
        _structured[cls] = llm.with_structured_output(cls, method="json_schema", strict=True, include_raw=True)

    instruction = HumanMessage(content=(
        "Return exactly the requested schema. Use only the declared field "
        "names; do not add rank, description, originatingService, or any "
        "other fields."))
    reminder = HumanMessage(content=(
        "Your last reply was rejected. Reply with ONE JSON object that FILLS IN the schema with real values. "
        "Do NOT output the schema itself (no 'properties', 'type' or 'description' keys)."))

    usage = None
    for attempt in range(STRUCTURED_TRIES):
        extra = [instruction] if attempt == 0 else [instruction, reminder]
        try:
            async with llm_lock:
                out = await _call_llm(_structured[cls], [*messages, *extra])
        except groq.BadRequestError as exc:
            if "json_validate_failed" not in str(exc):
                raise
            continue 
        raw = out.get("raw")
        usage = AIMessage(content="[structured call]", usage_metadata=getattr(raw, "usage_metadata", None))
        if out.get("parsed") is not None:
            return out["parsed"], usage
    return None, usage or AIMessage(content="[structured call failed]")


TOPOLOGY = (
    "System: api -> orders -> payments -> Postgres, plus a background worker that fulfils paid orders. "
    "Symptoms show up upstream of the cause: a caller that times out or returns 5xx because a dependency is "
    "slow or down is a VICTIM, not the cause."
)
ROLE_PROMPTS = {
    "metrics": (
        "You are the METRICS investigator. Call list_services first, then get_metrics for each focus service, deepest "
        "dependency first. Note error rate, p95 latency, memory_mb, db pool (available/waiting) and the worker queue. "
        "Flag a service that is slow, failing or leaking ON ITS OWN. Read-only: you cannot change anything."),
    "logs": (
        "You are the LOGS investigator. Call summarize_logs first. Then use trace_request on one failing request id from "
        "the summary to see which hop failed FIRST. Use search_logs or tail_logs only to test a specific idea (tail_logs "
        "with source='process' shows crash output). Report where errors originate, the error messages and counts. "
        "Read-only: you cannot change anything."),
    "changes": (
        "You are the CHANGES investigator. Call read_deploy_log first, then read_config for the focus services. Report "
        "recent deploys, config changes and restarts with exact old -> new values and how long ago. If nothing recent, say so. "
        "Read-only: you cannot change anything."),
}
VERIFIER_SYSTEM = (
    "You are the VERIFIER. Return valid JSON matching the requested schema. "
    "You get ranked root-cause hypotheses. Try to REFUTE the top one with the few tool calls you "
    "have: is the suspected service itself slow or failing in get_metrics? does a trace show the first failure in a "
    "different service? is there a recent change on it? Answer confident=true only if the evidence supports the top "
    "hypothesis and nothing contradicts it. If not confident, say which investigators should look again "
    "(investigate_more), which services (extra_focus) and why. Read-only: you cannot change anything."
)
SYNTH_SYSTEM = (
    "You are the SYNTHESIZER. Return exactly the requested JSON schema. "
    "Each hypothesis must contain only service, category, confidence, and evidence. "
    "Do not use rank, description, originatingService, or other field names. Combine the investigators' findings into ranked root-cause hypotheses. Use only the "
    "findings. Name the service where the problem ORIGINATES; a service that only reports errors because a dependency is "
    "slow or down is a victim. If an error spike starts right after a deploy or config change on a service, say so. "
    "Return more than one hypothesis only when the evidence shows separate problems."
)
ACTION_GUIDE = (
    "Choose ONE next step. restart_service fixes a crashed, hung, leaking or stalled process. rollback_change undoes a "
    "recent deploy or config change; settings such as db_pool_* and db.url_override only apply after the service restarts, "
    "so after rolling those back, restarting that service is the next step. Use escalate when the cause is outside your "
    "tools (for example the database itself is slow) or when a fix already failed. NEVER repeat anything listed under "
    "'already tried'. restart_service and rollback_change need a service."
)

PROPOSER_SYSTEM = (
    "You choose the next action. Return valid JSON matching the requested schema.\n"
    + SYSTEM_PROMPT
    + "\n"
    + ACTION_GUIDE
)
FINISH_HINT = (
    "Return exactly the requested JSON schema using only its declared field names. "
    "Do not call tools. Do not wrap the JSON in Markdown."
)
PROMPT_FINGERPRINT = hashlib.sha1(
    "".join([TOPOLOGY, *ROLE_PROMPTS.values(), VERIFIER_SYSTEM, SYNTH_SYSTEM, PROPOSER_SYSTEM]).encode()).hexdigest()[:8]


class InvState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    system: str
    task: str
    budget: int
    calls_used: int
    result: Optional[dict]


def _digest(messages) -> str:
    """Compact 'tool(args) -> output' lines (cheaper and safer than replaying the whole chat)."""
    names, lines = {}, []
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in m.tool_calls or []:
                names[tc["id"]] = f"{tc['name']}({', '.join(f'{k}={v}' for k, v in tc['args'].items())})"
        elif isinstance(m, ToolMessage):
            lines.append(f"- {names.get(m.tool_call_id, m.name)} -> {str(m.content)[:700]}")
    return "\n".join(lines) or "(no tool calls were made)"


def build_subgraph(role: str, output_cls):
    tool_node = ToolNode(tools_for(role))

    async def agent(state: InvState):
        response = await llm_step(role, [SystemMessage(content=state["system"])] + state["messages"])
        calls = list(getattr(response, "tool_calls", None) or [])
        room = state["budget"] - state["calls_used"]
        if len(calls) > room:  
            response.tool_calls = calls[:max(room, 0)]
            response.additional_kwargs.pop("tool_calls", None)
        return {"messages": [response], "calls_used": state["calls_used"] + len(response.tool_calls)}

    def after_agent(state: InvState):
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "finish"

    def after_tools(state: InvState):
        return "finish" if state["calls_used"] >= state["budget"] else "agent"

    async def finish(state: InvState):
        msgs = [SystemMessage(content=state["system"]),
                HumanMessage(content=f"{state['task']}\n\nTool results:\n{_digest(state['messages'])}\n\n{FINISH_HINT}")]
        parsed, usage = await llm_structured(output_cls, msgs)
        return {"result": parsed.model_dump() if parsed else None, "messages": [usage]}

    g = StateGraph(InvState)
    g.add_node("agent", agent)
    g.add_node("tools", tool_node)
    g.add_node("finish", finish)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", after_agent, {"tools": "tools", "finish": "finish"})
    g.add_conditional_edges("tools", after_tools, {"agent": "agent", "finish": "finish"})
    g.add_edge("finish", END)
    return g.compile()


subgraphs = {role: build_subgraph(role, Finding) for role in INVESTIGATOR_BUDGET}
subgraphs["verifier"] = build_subgraph("verifier", Verdict)

class IncidentState(TypedDict):
    alerts: list[dict]
    alert_text: str
    decision: dict
    messages: Annotated[list[BaseMessage], add_messages]  
    findings: Annotated[list[dict], operator.add]
    hypotheses: list[dict]
    verdict: dict
    verify_rounds: int
    proposal: dict
    approved: bool
    approval_id: str
    declines: int
    fix_attempts: int
    tried: list[dict]
    executed: Annotated[list[dict], operator.add]
    service_status: str
    recovered: Optional[bool]
    recovery: dict
    report: Optional[dict]

DOWNSTREAM = {"api": ["orders"], "orders": ["payments"], "payments": [], "worker": []}
LOG_RULES = {"service_down", "health_unhealthy", "health_degraded", "high_error_rate", "high_latency", "worker_backlog"}
EXPAND_RULES = LOG_RULES - {"worker_backlog"} 
KNOWN_RULES = LOG_RULES | {"high_memory"}
DEPTH = {"payments": 0, "worker": 0, "orders": 1, "api": 2} 


def downstream(service: str) -> set:
    found, stack = set(), list(DOWNSTREAM.get(service, []))
    while stack:
        s = stack.pop()
        if s not in found:
            found.add(s)
            stack.extend(DOWNSTREAM.get(s, []))
    return found


def decide(alerts: list[dict]) -> dict:
    rules = {a["rule"] for a in alerts}
    if not alerts or not rules <= KNOWN_RULES:  
        return {"investigators": sorted(INVESTIGATOR_BUDGET), "budgets": dict(INVESTIGATOR_BUDGET),
                "focus_services": sorted(DEPTH, key=lambda s: DEPTH[s]), "alert_kinds": sorted(rules)}
    investigators, focus = {"metrics", "changes"}, set()
    for a in alerts:
        focus.add(a["service"])
        if a["rule"] in LOG_RULES:
            investigators.add("logs")
        if a["rule"] in EXPAND_RULES:
            focus |= downstream(a["service"])
    return {"investigators": sorted(investigators), "budgets": dict(INVESTIGATOR_BUDGET),
            "focus_services": sorted(focus, key=lambda s: DEPTH.get(s, 9)), "alert_kinds": sorted(rules)}


def alert_router(state: IncidentState):
    return {"decision": decide(state["alerts"]), "verify_rounds": 0, "declines": 0, "fix_attempts": 0}


def _payload(state, role: str, focus: list, hint: str = ""):
    return {"role": role, "alert_text": state["alert_text"], "focus_services": focus,
            "budget": state["decision"]["budgets"][role], "hint": hint}


def fan_out(state: IncidentState):
    d = state["decision"]
    return [Send(f"{r}_investigator", _payload(state, r, d["focus_services"])) for r in d["investigators"]]


def make_investigator_node(role: str):
    async def node(payload: dict):
        task = (f"{payload['alert_text']}\n\nFocus services (deepest dependency first): {', '.join(payload['focus_services'])}"
                + (f"\nExtra instruction: {payload['hint']}" if payload.get("hint") else ""))
        system = f"{TOPOLOGY}\n\n{ROLE_PROMPTS[role]}\nYou may make at most {payload['budget']} tool calls."
        out = await subgraphs[role].ainvoke({"messages": [HumanMessage(content=task)], "system": system, "task": task, "budget": payload["budget"], "calls_used": 0, "result": None})
        finding = out.get("result") or {"summary": "(no result)", "evidence": [], "suspects": []}
        return {"findings": [{"investigator": role, **finding}], "messages": out["messages"],
                "tool_trace": _digest(out["messages"]).splitlines()}
    return node


def _findings_text(findings: list[dict]) -> str:
    return "\n".join(f"[{f['investigator']}] {f['summary']} | evidence: {'; '.join(f['evidence'])} | suspects: {'; '.join(f['suspects'])}"
                     for f in findings) or "(none)"


async def synthesizer(state: IncidentState):
    msgs = [SystemMessage(content=SYNTH_SYSTEM),
            HumanMessage(content=f"{state['alert_text']}\n\nFindings:\n{_findings_text(state['findings'])}")]
    parsed, usage = await llm_structured(Synthesis, msgs)
    hyps = sorted((h.model_dump() for h in parsed.hypotheses), key=lambda h: -h["confidence"]) if parsed else []
    return {"hypotheses": hyps, "messages": [usage]}


async def verifier(state: IncidentState):
    rounds = state.get("verify_rounds", 0) + 1
    if not state["hypotheses"]: 
        return {"verdict": {"confident": False, "reason": "no hypothesis", "investigate_more": [], "extra_focus": []},
                "verify_rounds": rounds}
    hyps = "\n".join(f"{i + 1}. {h['service']} / {h['category']} (confidence {h['confidence']:.2f}): {h['evidence']}"
                     for i, h in enumerate(state["hypotheses"]))
    task = f"{state['alert_text']}\n\nRanked hypotheses:\n{hyps}\n\nInvestigator findings:\n{_findings_text(state['findings'])}"
    system = f"{TOPOLOGY}\n\n{VERIFIER_SYSTEM}\nYou may make at most {VERIFIER_BUDGET} tool calls."
    out = await subgraphs["verifier"].ainvoke({"messages": [HumanMessage(content=task)], "system": system, "task": task, "budget": VERIFIER_BUDGET, "calls_used": 0, "result": None})
    verdict = out.get("result") or {"confident": False, "reason": "no verdict", "investigate_more": [], "extra_focus": []}
    return {"verdict": verdict, "verify_rounds": rounds, "messages": out["messages"],
            "tool_trace": _digest(out["messages"]).splitlines()}


def route_after_verifier(state: IncidentState):
    v = state["verdict"]
    if v["confident"]:
        return "proposer"
    if state["verify_rounds"] == 1 and v["investigate_more"]:  
        focus = v["extra_focus"] or state["decision"]["focus_services"]
        return [Send(f"{r}_investigator", _payload(state, r, focus, hint=v["reason"])) for r in v["investigate_more"]]
    return "final_report"

async def proposer(state: IncidentState):
    tried = state.get("tried", [])
    hyps = "\n".join(f"{i + 1}. {h['service']} / {h['category']} (confidence {h['confidence']:.2f}): {h['evidence']}"
                     for i, h in enumerate(state["hypotheses"]))
    ctx = (f"{state['alert_text']}\n\nRanked hypotheses:\n{hyps}\n\nVerifier: {state['verdict']['reason']}\n"
           f"Already tried: {json.dumps(tried) if tried else 'nothing'}")
    if state.get("recovery", {}).get("problems"):
        ctx += f"\nAfter the last fix the system still shows: {'; '.join(state['recovery']['problems'])}"
    parsed, usage = await llm_structured(Proposal, [SystemMessage(content=PROPOSER_SYSTEM), HumanMessage(content=ctx)])
    prop = parsed.model_dump() if parsed else {"action": "escalate", "service": None, "reason": "no valid proposal"}
    key = f"{prop['action']}:{prop['service']}"
    if prop["action"] != "escalate":
        if not prop["service"]:
            prop = {"action": "escalate", "service": None, "reason": "proposal had no service"}
        elif any(t["key"] == key for t in tried):  
            prop = {"action": "escalate", "service": None, "reason": f"{key} was already tried; escalating instead"}
    return {"proposal": prop, "messages": [usage]}


def route_after_proposer(state: IncidentState):
    return "final_report" if state["proposal"]["action"] == "escalate" else "approval"


async def approval(state: IncidentState):
    p = state["proposal"]
    verb = "restarting" if p["action"] == "restart_service" else "rolling back the latest change on"
    decision = interrupt({"type": "approval", "action": p["action"], "service": p["service"], "reason": p["reason"],
                          "instruction": f"Approve {verb} {p['service']}? (yes/no)"})
    if isinstance(decision, str) and decision.strip().lower() == "yes":
        return {"approved": True, "approval_id": approvals.grant(p["action"], p["service"], approved_by="human")}
    return {"approved": False, "declines": state.get("declines", 0) + 1,
            "tried": state.get("tried", []) + [{"key": f"{p['action']}:{p['service']}", "outcome": "declined by the human"}]}


def route_after_approval(state: IncidentState):
    if state["approved"]:
        return "executor"
    return "proposer" if state["declines"] < MAX_DECLINES else "final_report"


async def executor(state: IncidentState):
    """The only node that calls write tools (through the MCP server, which also checks the approval slip)."""
    p, n = state["proposal"], state.get("fix_attempts", 0) + 1
    result = _as_text(await _mcp[p["action"]].ainvoke({"service": p["service"], "approval_id": state["approval_id"]}))
    call_id = f"exec_{n}"
    try:
        ok = json.loads(result).get("executed") is True
    except ValueError:
        ok = False
    return {
        "messages": [AIMessage(content="", tool_calls=[{"name": p["action"], "args": {"service": p["service"], "reason": p["reason"]}, "id": call_id}]), ToolMessage(content=result, tool_call_id=call_id, name=p["action"])],
        "fix_attempts": n,
        "executed": [{"action": p["action"], "service": p["service"], "ok": ok}],
        "tried": state.get("tried", []) + [{"key": f"{p['action']}:{p['service']}", "outcome": "executed" if ok else "failed to execute"}],
    }


def _json(text: str) -> dict:
    try:
        return json.loads(text)
    except ValueError:
        return {}


async def health_check(state: IncidentState):
    svc, status = state["proposal"]["service"], "unknown"
    for _ in range(6):
        status = _json(_as_text(await _mcp["health_check"].ainvoke({"service": svc}))).get("status", "unknown")
        if status == "ok":
            break
        await asyncio.sleep(HEALTH_POLL_S)
    return {"service_status": status}


async def recovery_check(state: IncidentState):
    await asyncio.sleep(RECOVERY_WAIT_S)
    services = list(dict.fromkeys(state["decision"]["focus_services"] + [h["service"] for h in state["hypotheses"]]))
    problems = []
    for s in services:
        h = _json(_as_text(await _mcp["health_check"].ainvoke({"service": s})))
        m = _json(_as_text(await _mcp["get_metrics"].ainvoke({"service": s, "window_s": 20})))
        if h.get("status") != "ok":
            problems.append(f"{s}: health {h.get('status', 'unknown')}")
        if "error" in m:
            problems.append(f"{s}: not responding")
            continue
        busy = (m.get("requests_in_window") or 0) >= 5
        if busy and (m.get("error_rate") or 0) > ERROR_RATE_OK:
            problems.append(f"{s}: {m['error_rate']:.0%} of requests fail")
        if busy and (m.get("latency_ms", {}).get("p95") or 0) > P95_OK_MS:
            problems.append(f"{s}: p95 latency {m['latency_ms']['p95']:.0f} ms")
        if (m.get("memory_mb") or 0) > MEMORY_OK_MB:
            problems.append(f"{s}: memory {m['memory_mb']:.0f} MB")
        w = m.get("worker")
        if w and (w.get("queue_depth") or 0) >= QUEUE_OK:
            problems.append(f"{s}: {w['queue_depth']} paid orders waiting")
    return {"recovered": not problems, "recovery": {"problems": problems}}


def route_after_recovery(state: IncidentState):
    if state["recovered"] or state["fix_attempts"] >= MAX_FIX_ATTEMPTS:
        return "final_report"
    return "proposer" 

async def final_report(state: IncidentState):
    hyps = state.get("hypotheses", [])
    keep = [h for h in hyps if h["confidence"] >= 0.5] or hyps[:1]
    done = [e for e in state.get("executed", []) if e["ok"]]
    resolved = bool(state.get("recovered"))
    prop = state.get("proposal") or {}
    if resolved:
        escalate, reason = False, None
    else:
        escalate = True
        if prop.get("action") == "escalate":
            reason = prop["reason"]
        elif state.get("declines", 0) >= MAX_DECLINES:
            reason = "the human declined the proposed actions"
        elif done:
            reason = "recovery was not confirmed after the fix attempts: " + "; ".join(state.get("recovery", {}).get("problems", []))
        else:
            reason = "the cause could not be verified with confidence: " + state.get("verdict", {}).get("reason", "")
    causes = "; ".join(f"{h['service']} ({h['category']})" for h in keep) or "unknown"
    summary = (f"Likely root cause: {causes}. Actions: {', '.join(f'{e['action']} {e['service']}' for e in done) or 'none'}. "
               f"Status: {'recovered' if resolved else 'not recovered, escalate to a human'}.")
    report = IncidentReport(
        root_causes=[RootCause(service=h["service"], category=h["category"], evidence=h["evidence"]) for h in keep],
        summary=summary, actions_taken=[f"{e['action']} on {e['service']}" for e in done],
        resolved=resolved, escalate_to_human=escalate, escalation_reason=reason)
    return {"report": report.model_dump()}


memory = MemorySaver()
INVESTIGATOR_NODES = [f"{r}_investigator" for r in INVESTIGATOR_BUDGET]

graph = StateGraph(IncidentState)
graph.add_node("alert_router", alert_router)
for role in INVESTIGATOR_BUDGET:
    graph.add_node(f"{role}_investigator", make_investigator_node(role))
for name, fn in [("synthesizer", synthesizer), ("verifier", verifier), ("proposer", proposer), ("approval", approval),
                 ("executor", executor), ("health_check", health_check), ("recovery_check", recovery_check),
                 ("final_report", final_report)]:
    graph.add_node(name, fn)

graph.add_edge(START, "alert_router")
graph.add_conditional_edges("alert_router", fan_out, INVESTIGATOR_NODES)
for node in INVESTIGATOR_NODES:
    graph.add_edge(node, "synthesizer")
graph.add_edge("synthesizer", "verifier")
graph.add_conditional_edges("verifier", route_after_verifier, ["proposer", "final_report", *INVESTIGATOR_NODES])
graph.add_conditional_edges("proposer", route_after_proposer, ["approval", "final_report"])
graph.add_conditional_edges("approval", route_after_approval, ["executor", "proposer", "final_report"])
graph.add_edge("executor", "health_check")
graph.add_edge("health_check", "recovery_check")
graph.add_conditional_edges("recovery_check", route_after_recovery, ["final_report", "proposer"])
graph.add_edge("final_report", END)

chatbot = graph.compile(checkpointer=memory)
