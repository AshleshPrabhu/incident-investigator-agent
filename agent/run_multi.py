
import argparse
import inspect
import sys
import uuid

from langgraph.types import Command

from agent.multi_backend import chatbot, run_async
from agent.run_baseline import ask_human, format_alert


async def run_incident(payload: dict, decide, on_step=None, thread_id: str | None = None) -> dict:
    config = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}, "recursion_limit": 80}
    inputs = {"alerts": payload["alerts"], "alert_text": format_alert(payload), "messages": [], "findings": [],
              "executed": [], "tried": [], "verify_rounds": 0, "declines": 0, "fix_attempts": 0}

    while True:
        interrupts = []
        async for chunk in chatbot.astream(inputs, config=config, stream_mode="updates"):
            if "__interrupt__" in chunk:
                interrupts = list(chunk["__interrupt__"])
                continue
            if on_step:
                on_step(chunk)
        if not interrupts:
            break
        decisions = {}
        for interrupt_item in interrupts:
            decision = decide(interrupt_item.value)
            if inspect.isawaitable(decision):
                decision = await decision
            decisions[interrupt_item.id] = decision
        inputs = Command(resume=next(iter(decisions.values())) if len(decisions) == 1 else decisions)

    state = await chatbot.aget_state(config)
    return state.values


async def partial_state(thread_id: str) -> dict:
    state = await chatbot.aget_state({"configurable": {"thread_id": thread_id}})
    return state.values or {"messages": [], "report": None}


def print_step(chunk: dict) -> None:
    for node, u in chunk.items():
        if not u:
            continue
        if node == "alert_router":
            d = u["decision"]
            print(f"[router] investigators={d['investigators']} focus={d['focus_services']}")
        elif node.endswith("_investigator"):
            print(f"[{u['findings'][0]['investigator']}] {u['findings'][0]['summary'][:170]}")
        elif node == "synthesizer":
            print("[synthesizer]", "; ".join(f"{h['service']}/{h['category']} {h['confidence']:.2f}" for h in u["hypotheses"]))
        elif node == "verifier":
            print(f"[verifier] confident={u['verdict']['confident']} - {u['verdict']['reason'][:150]}")
        elif node == "proposer":
            p = u["proposal"]
            print(f"[proposer] {p['action']} {p['service']} - {p['reason'][:140]}")
        elif node == "approval":
            print("[approval]", "approved" if u.get("approved") else "declined")
        elif node == "executor":
            print("[executor]", u["executed"][0])
        elif node == "recovery_check":
            print(f"[recovery] recovered={u['recovered']} {u['recovery']['problems']}")
        elif node == "final_report":
            r = u["report"]
            print(f"[report] resolved={r['resolved']} escalate={r['escalate_to_human']} causes={[(c['service'], c['category']) for c in r['root_causes']]}")


if __name__ == "__main__":
    from bench.environment import live_system, trigger_incident

    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    a = ap.parse_args()
    with live_system() as env:
        payload = trigger_incident(a.scenario)
        if payload is None:
            sys.exit("watcher never raised an alert; is the system running?")
        print(format_alert(payload), "\n")
        run_async(run_incident(payload, ask_human, print_step))
        print("\nchecking whether the system recovered...")
        print("recovered:", env.recovered(incident_id=payload.get("incident_id")))
