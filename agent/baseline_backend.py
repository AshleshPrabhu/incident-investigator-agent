import asyncio
import json
import os
import sys
import threading
import time
from typing import Annotated, List, Literal, Optional, TypedDict

import groq
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool, tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_groq import ChatGroq
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import interrupt

from mcp_server import approvals
from target_app.common.config import ROOT, SERVICES

load_dotenv()

MAX_TOOL_CALLS = 15  
TPM = int(os.getenv("GROQ_TPM", "8000")) 

_ASYNC_LOOP = asyncio.new_event_loop()
_ASYNC_THREAD = threading.Thread(target=_ASYNC_LOOP.run_forever, daemon=True)
_ASYNC_THREAD.start()


def run_async(coro):
    return asyncio.run_coroutine_threadsafe(coro, _ASYNC_LOOP).result()


llm = ChatGroq(
    model="openai/gpt-oss-120b",
    reasoning_effort=os.getenv("REASONING_EFFORT", "low"),
    max_retries=0,  
)

class ProviderUnavailable(Exception):
    """Groq cannot serve this request (daily cap, limit that kept failing, outage, bad key).
    The benchmark EXCLUDES these runs from the accuracy numbers: it is not the agent's fault.
    fatal=True means retrying now is pointless (e.g. the daily token cap), so the whole run should stop."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


MAX_LLM_RETRIES = int(os.getenv("MAX_LLM_RETRIES", "4"))
RETRY_BACKOFF_S = float(os.getenv("RETRY_BACKOFF_S", "3"))
llm_stats = {"retries": 0, "waited_s": 0.0}  


def reset_llm_stats():
    llm_stats["retries"] = 0
    llm_stats["waited_s"] = 0.0


class RootCause(BaseModel):
    service: Literal["api", "orders", "payments", "worker"] = Field(
        ..., description="The service where the problem ORIGINATES (not a service that merely shows symptoms)."
    )
    category: Literal[
        "latency", "crash", "memory_leak", "bad_deploy", "db_slow", "bad_config", "stalled", "error_spike", "unknown"
    ] = Field(
        ...,
        description=(
            "latency=handlers slow, crash=process dead, memory_leak=memory growing, "
            "bad_deploy=a recent deploy introduced errors, db_slow=database queries slow / pool exhausted, "
            "bad_config=a wrong setting or credential, stalled=background worker not progressing, "
            "error_spike=random errors with no recent change"
        ),
    )
    evidence: str = Field(..., description="One or two sentences citing what you observed.")


class IncidentReport(BaseModel):
    root_causes: List[RootCause] = Field(default_factory=list)
    summary: str
    actions_taken: List[str] = Field(default_factory=list)
    resolved: bool = Field(..., description="True only if you verified recovery after your action.")
    escalate_to_human: bool = Field(..., description="True if a human must take over (cause not fixable with your tools).")
    escalation_reason: Optional[str] = None



def _as_text(result) -> str:
    """MCP tools return a list of content blocks; Groq expects plain text for tool results."""
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in result)
    return str(result)


def _text_tool(mcp_tool) -> StructuredTool:
    async def _run(**kwargs) -> str:
        return _as_text(await mcp_tool.ainvoke(kwargs))

    return StructuredTool(
        name=mcp_tool.name,
        description=mcp_tool.description,
        args_schema=mcp_tool.args_schema,
        coroutine=_run,
    )


client = MultiServerMCPClient(
    {
        "incident": {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-m", "mcp_server.server"],
            "cwd": str(ROOT),
        }
    }
)

_mcp = {t.name: t for t in run_async(client.get_tools())}
WRITE_TOOLS = ("restart_service", "rollback_change")
read_tools = [_text_tool(t) for name, t in _mcp.items() if name not in WRITE_TOOLS]

async def _summary_logs_alias(**kwargs) -> str:
    return _as_text(await _mcp["summarize_logs"].ainvoke(kwargs))


summary_logs_alias = StructuredTool(
    name="summary_logs",
    description=(
        "Compatibility alias for summarize_logs. Use this to group warning and error logs; "
        "it has the same arguments and behavior as summarize_logs."
    ),
    args_schema=_mcp["summarize_logs"].args_schema,
    coroutine=_summary_logs_alias,
)
read_tools.append(summary_logs_alias)


async def _execute_write(action: str, service: str, decision) -> str:
    """Runs only AFTER a human said yes. The approval_id is created here, never by the LLM."""
    if isinstance(decision, str) and decision.strip().lower() == "yes":
        approval_id = approvals.grant(action, service, approved_by="human")
        return _as_text(await _mcp[action].ainvoke({"service": service, "approval_id": approval_id}))
    return json.dumps({"executed": False, "result": "declined by human", "hint": "Do not repeat this action. Propose something different or escalate."})


@tool
async def restart_service(service: str, reason: str) -> str:
    """
    Restart one service (api, orders, payments or worker). Causes brief downtime.
    Does NOT undo a bad config or a bad deploy (use rollback_change for those).

    HUMAN-IN-THE-LOOP:
    This tool pauses and waits for a human to approve before anything is restarted.
    Always give a clear reason. Propose one action at a time.
    """
    if service not in SERVICES:
        return f"unknown service '{service}'. Valid services: {', '.join(SERVICES)}"
    decision = interrupt({
        "type": "approval",
        "action": "restart_service",
        "service": service,
        "reason": reason,
        "instruction": f"Approve restarting {service}? (yes/no)",
    })
    return await _execute_write("restart_service", service, decision)


@tool
async def rollback_change(service: str, reason: str) -> str:
    """
    Roll back the most recent deploy or config change on one service.
    If the result says restart_required, that service must also be restarted.

    HUMAN-IN-THE-LOOP:
    This tool pauses and waits for a human to approve before anything is rolled back.
    Always give a clear reason. Propose one action at a time.
    """
    if service not in SERVICES:
        return f"unknown service '{service}'. Valid services: {', '.join(SERVICES)}"
    decision = interrupt({
        "type": "approval",
        "action": "rollback_change",
        "service": service,
        "reason": reason,
        "instruction": f"Approve rolling back the latest change on {service}? (yes/no)",
    })
    return await _execute_write("rollback_change", service, decision)


tools = [*read_tools, restart_service, rollback_change]
llm_with_tools = llm.bind_tools(tools)
report_llm = llm.with_structured_output(IncidentReport)

class IncidentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    tool_calls_used: int
    report: Optional[dict]

SYSTEM_PROMPT = """You are an on-call SRE agent. An alert fired for a small system:
api -> orders -> payments -> Postgres, plus a background worker that fulfils paid orders.

Investigate with the tools, find the root cause, and fix it if it is safe to do so.

Guidelines:
- Use the exact registered tool names: list_services, health_check, get_metrics, summarize_logs,
  tail_logs, search_logs, trace_request, read_deploy_log, and read_config. (summary_logs is also
  accepted as a compatibility alias.) Start with list_services and get_metrics, then summarize_logs.
  Use trace_request to follow one
  failing request across services. Check read_deploy_log and read_config for recent changes.
- Symptoms often appear in a different service than the cause. Do not blame a service just because
  it shows errors; find where the problem originates.
- Only act when you are confident. restart_service and rollback_change need human approval
  (the system asks automatically). Propose ONE action at a time, then check get_metrics to see if it helped.
- When a service is confirmed to be crashed, stopped, or unreachable and restarting it is the
  documented safe remediation, you MUST propose restart_service for that service before giving
  your final summary. Do not stop at a diagnosis when a safe fix is available.
- Never claim that an action was completed unless the corresponding write tool returned
  executed=true. The benchmark scores actual tool execution, not claims in your summary.
- Call trace_request only when you have a real request ID of at least six hexadecimal characters
  from a tool result; never use placeholders such as '?' or 'unknown'.
- If an action does not help, or the cause is outside what your tools can change (for example the
  database itself is slow), stop and recommend escalating to a human instead of repeating actions.
- Finish with a short message: root cause(s), evidence, what you did, current status.
- After restart_service returns, inspect its healthy field.
- If healthy=true, do not call more investigation tools. Give the final summary.
- If healthy=false, do not repeat the restart. Give the final summary and explain
  that the restart failed to restore health."""

REPORT_SYSTEM = """Turn the incident investigation below into a structured report.
List every distinct root cause (an incident can have more than one). Use only what the investigation shows."""

class TokenThrottle:
    """Sliding 60 s window of tokens used; waits until the next call fits under 85% of the plan's TPM."""

    def __init__(self, tpm: int, budget: float = 0.85):
        self.tpm = tpm
        self.budget = budget
        self.events: list[tuple[float, int]] = []  

    async def wait(self, estimated: int):
        while self.tpm:
            now = time.time()
            self.events = [(t, n) for t, n in self.events if now - t < 60]
            if not self.events or sum(n for _, n in self.events) + estimated <= self.tpm * self.budget:
                return
            delay = max(self.events[0][0] + 60 - now + 0.25, 0.5)
            llm_stats["waited_s"] += delay
            await asyncio.sleep(delay)

    def record(self, tokens: int):
        self.events.append((time.time(), tokens))


throttle = TokenThrottle(TPM)
SCHEMA_TOKENS = int(len(json.dumps([convert_to_openai_tool(t) for t in tools])) / 3.2)  
EST_COMPLETION = 600


def _estimate_tokens(messages) -> int:
    text = " ".join(str(m.content) + str(getattr(m, "tool_calls", "")) for m in messages)
    return int(len(text) / 3.2) + SCHEMA_TOKENS + EST_COMPLETION


def _retry_delay(exc, attempt: int) -> float:
    try:
        return max(float(exc.response.headers.get("retry-after")), 0.2)
    except (TypeError, ValueError, AttributeError):
        return RETRY_BACKOFF_S * (2 ** attempt)


async def _call_llm(model, messages):
    """One LLM call with throttling and retries. Raises ProviderUnavailable when Groq can't serve it."""
    for attempt in range(MAX_LLM_RETRIES + 1):
        await throttle.wait(_estimate_tokens(messages))
        try:
            response = await model.ainvoke(messages)
            break
        except groq.GroqError as exc:
            text = str(exc)
            if "per day" in text.lower(): 
                raise ProviderUnavailable(f"Groq daily limit reached: {text[:200]}", fatal=True) from exc
            if isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError)):
                raise ProviderUnavailable(f"Groq rejected the API key: {text[:200]}", fatal=True) from exc
            if isinstance(exc, groq.APIStatusError) and exc.status_code == 413:
                raise ProviderUnavailable(f"request too large for your TPM limit: {text[:200]}") from exc
            retryable = isinstance(exc, (groq.RateLimitError, groq.APIConnectionError, groq.InternalServerError))
            if retryable and attempt < MAX_LLM_RETRIES:
                delay = _retry_delay(exc, attempt)
                llm_stats["retries"] += 1
                llm_stats["waited_s"] += delay
                await asyncio.sleep(delay)
                continue
            if retryable:
                raise ProviderUnavailable(
                    f"Groq still failing after {attempt} retries: {type(exc).__name__}: {text[:200]}") from exc
            raise
    usage = getattr(response, "usage_metadata", None) or {}
    throttle.record(usage.get("total_tokens") or _estimate_tokens(messages))
    return response

async def agent_node(state: IncidentState):
    """LLM node that may answer or request tool calls."""
    messages = [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
    used = state.get("tool_calls_used", 0)

    if used >= MAX_TOOL_CALLS: 
        messages.append(HumanMessage(content="Tool budget used up. Give your final summary now: root cause, "
                                             "what you did, and whether a human must take over."))
        response = await _call_llm(llm, messages)
    else:
        response = await _call_llm(llm_with_tools, messages)

    return {"messages": [response], "tool_calls_used": used + len(getattr(response, "tool_calls", []) or [])}


tool_node = ToolNode(tools)


async def report_node(state: IncidentState):
    """Turns the investigation into a structured IncidentReport (used by the scorer)."""
    alert = state["messages"][0]
    last = state["messages"][-1]
    if len(str(last.content)) > 80: 
        context = [alert, last]
    else:
        context = state["messages"]
    report = await _call_llm(report_llm, [SystemMessage(content=REPORT_SYSTEM)] + context)
    return {"report": report.model_dump()}

memory = MemorySaver()

graph = StateGraph(IncidentState)
graph.add_node("agent_node", agent_node)
graph.add_node("tools", tool_node)
graph.add_node("report_node", report_node)

graph.add_edge(START, "agent_node")
graph.add_conditional_edges("agent_node", tools_condition, {"tools": "tools", END: "report_node"})
graph.add_edge("tools", "agent_node")
graph.add_edge("report_node", END)

chatbot = graph.compile(checkpointer=memory)
