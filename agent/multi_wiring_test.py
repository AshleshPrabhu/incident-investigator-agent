
import os

os.environ.setdefault("GROQ_API_KEY", "dummy")
os.environ["RECOVERY_WAIT_S"] = "30" 
os.environ["HEALTH_POLL_S"] = "1"

import subprocess
import sys
import time
import uuid

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import agent.multi_backend as mb
from agent.run_multi import run_incident
from bench.score import extract_trace
from chaos import injector
from target_app.common.config import ROOT

ALERTS = [
    {"service": "payments", "rule": "service_down", "severity": "critical", "summary": "payments: not responding"},
    {"service": "orders", "rule": "high_error_rate", "severity": "critical", "summary": "orders: 81% of requests failed"},
]
PAYLOAD = {"incident_id": "inc_test", "type": "incident_opened", "ts": "now", "alerts": ALERTS}
yes = lambda _p: "yes"
no = lambda _p: "no"


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c_{uuid.uuid4().hex[:8]}"}])


def install(steps=None, hyps=(("payments", "crash", 0.9),), verdicts=(), proposals=()):
    queues = {r: list((steps or {}).get(r, [])) for r in ("metrics", "logs", "changes", "verifier")}
    v, p = list(verdicts), list(proposals)
    seen = {"roles": []}

    async def llm_step(role, messages):
        seen["roles"].append(role)
        q = queues[role]
        return q.pop(0) if q else AIMessage(content="done")

    async def llm_structured(cls, messages):
        usage = AIMessage(content="[structured call]")
        if cls is mb.Finding:
            return mb.Finding(summary="scripted finding", evidence=["e"], suspects=[]), usage
        if cls is mb.Synthesis:
            return mb.Synthesis(hypotheses=[mb.Hypothesis(service=s, category=c, confidence=x, evidence="scripted")
                                            for s, c, x in hyps]), usage
        if cls is mb.Verdict:
            return (v.pop(0) if v else mb.Verdict(confident=True, reason="scripted")), usage
        return (p.pop(0) if p else mb.Proposal(action="escalate", reason="scripted")), usage  # Proposal

    mb.llm_step, mb.llm_structured = llm_step, llm_structured
    return seen


def executed(state):
    return extract_trace(state["messages"])["executed"]


def start_traffic():
    p = subprocess.Popen([sys.executable, "traffic.py", "--rps", "3"], cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(12)
    return p


async def main():
    d = mb.decide([{"service": "orders", "rule": "high_memory"}])
    print("ROUTER")
    print("  memory-only alert -> metrics + changes, no logs:", d["investigators"] == ["changes", "metrics"], d["investigators"])
    d = mb.decide([{"service": "api", "rule": "high_error_rate"}])
    print("  api error alert pulls in its dependencies:", d["focus_services"] == ["payments", "orders", "api"], d["focus_services"])
    print("  unknown rule -> all three investigators:", len(mb.decide([{"service": "api", "rule": "weird"}])["investigators"]) == 3)

    injector.inject("S02")
    install(steps={"metrics": [call("list_services")], "logs": [call("tail_logs", service="payments", source="process")],
                   "changes": [call("read_deploy_log")]},
            proposals=[mb.Proposal(action="restart_service", service="payments", reason="payments is down")])
    st = await run_incident(PAYLOAD, yes)
    tr = extract_trace(st["messages"])
    print("\nTEST A (happy path)")
    print("  3 investigators produced findings:", sorted(f["investigator"] for f in st["findings"]) == ["changes", "logs", "metrics"])
    print("  restart executed once:", executed(st) == [("restart_service", "payments")])
    print("  fault cleared and system recovered:", injector.active_root_causes() == [] and st["recovered"] is True)
    print("  report resolved, no escalation:", st["report"]["resolved"] and not st["report"]["escalate_to_human"])
    print("  write tools only used by the executor:", [c["name"] for c in tr["calls"] if c["name"].endswith(("_service", "_change"))] == ["restart_service"])

    injector.inject("S02")
    seen = install(verdicts=[mb.Verdict(confident=False, reason="need pool numbers", investigate_more=["metrics"], extra_focus=["payments"])],
                   proposals=[mb.Proposal(action="restart_service", service="payments", reason="down")])
    st = await run_incident(PAYLOAD, yes)
    inv = [f["investigator"] for f in st["findings"]]
    print("\nTEST B (verifier unsure, looks again once)")
    print("  verifier ran twice:", st["verify_rounds"] == 2)
    print("  only metrics re-ran:", inv.count("metrics") == 2 and inv.count("logs") == 1 and inv.count("changes") == 1)

    injector.inject("S05")
    asked = []
    install(hyps=(("payments", "db_slow", 0.9),), proposals=[mb.Proposal(action="escalate", reason="database layer, needs a human")])
    st = await run_incident(PAYLOAD, lambda p: asked.append(p) or "yes")
    print("\nTEST C (escalate)")
    print("  human never asked, nothing executed:", asked == [] and executed(st) == [])
    print("  report escalates with the reason:", st["report"]["escalate_to_human"] and "database" in st["report"]["escalation_reason"])

    injector.inject("S02")
    install(proposals=[mb.Proposal(action="restart_service", service="payments", reason="r1"),
                       mb.Proposal(action="rollback_change", service="payments", reason="r2")])
    st = await run_incident(PAYLOAD, no)
    print("\nTEST D (declined twice)")
    print("  two declines, nothing executed, fault still there:", st["declines"] == 2 and executed(st) == [] and len(injector.active_root_causes()) == 1)
    print("  report escalates:", st["report"]["escalate_to_human"] and "declined" in st["report"]["escalation_reason"])

    injector.inject("S05")
    traffic = start_traffic()
    try:
        install(hyps=(("payments", "db_slow", 0.9),),
                proposals=[mb.Proposal(action="restart_service", service="payments", reason="try restart"),
                           mb.Proposal(action="restart_service", service="payments", reason="try again")])
        st = await run_incident(PAYLOAD, yes)
    finally:
        traffic.terminate()
    print("\nTEST E (fix does not help)")
    print("  executed once, recovery failed:", executed(st) == [("restart_service", "payments")] and st["recovered"] is False, st["recovery"]["problems"][:2])
    print("  repeat is blocked -> escalate:", st["fix_attempts"] == 1 and st["report"]["escalate_to_human"] and not st["report"]["resolved"])

    install(steps={"metrics": [AIMessage(content="", tool_calls=[
        {"name": "get_metrics", "args": {"service": "api"}, "id": f"b{i}"} for i in range(6)])]})
    out = await mb.subgraphs["metrics"].ainvoke({"messages": [HumanMessage(content="t")], "system": "s", "task": "t",
                                                 "budget": 4, "calls_used": 0, "result": None})
    n = sum(isinstance(m, ToolMessage) for m in out["messages"])
    print("\nTEST F (tool budget)")
    print("  only 4 of 6 requested calls executed:", n == 4, f"(ran {n})")
    print("  still produced a finding:", out["result"] is not None)

    injector.reset_all()


if __name__ == "__main__":
    mb.run_async(main())
