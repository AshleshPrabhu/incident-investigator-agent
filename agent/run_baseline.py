import argparse
import sys
import uuid

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from agent.baseline_backend import chatbot, run_async


def format_alert(payload: dict) -> str:
    """Turn the watcher's incident webhook into the text the agent receives."""
    lines = [f"ALERT {payload['incident_id']} ({payload['type']}) at {payload['ts']}"]
    for a in payload["alerts"]:
        lines.append(f"- [{a['severity']}] {a['summary']}")
    return "\n".join(lines)


async def run_incident(alert_text: str, decide, on_step=None, thread_id: str | None = None) -> dict:
    """
    Runs the graph until it finishes. `decide(interrupt_payload) -> "yes"/"no"` plays the human.
    Returns the final graph state (messages, tool_calls_used, report).
    """
    config = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}, "recursion_limit": 80}
    inputs = {"messages": [HumanMessage(content=alert_text)], "tool_calls_used": 0}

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

        decisions = {i.id: decide(i.value) for i in interrupts}
        resume = next(iter(decisions.values())) if len(decisions) == 1 else decisions
        inputs = Command(resume=resume)

    state = await chatbot.aget_state(config)
    return state.values


async def partial_state(thread_id: str) -> dict:
    """What the agent did before a crash / rate-limit cut it off."""
    state = await chatbot.aget_state({"configurable": {"thread_id": thread_id}})
    return state.values or {"messages": [], "report": None}


def print_step(chunk: dict) -> None:
    for node, update in chunk.items():
        if node == "agent_node":
            msg = update["messages"][-1]
            for tc in msg.tool_calls:
                print(f"  agent -> {tc['name']}({', '.join(f'{k}={v!r}' for k, v in tc['args'].items())})")
            if not msg.tool_calls and msg.content:
                print(f"\nAGENT: {msg.content}\n")
        elif node == "tools":
            for m in update["messages"]:
                print(f"    <- {str(m.content)[:200].replace(chr(10), ' ')}")
        elif node == "report_node":
            print("REPORT:", update["report"])


def ask_human(payload: dict) -> str:
    print(f"\nHITL: {payload['instruction']}")
    print(f"      reason from agent: {payload['reason']}")
    return input("Your decision (yes/no): ").strip().lower()


if __name__ == "__main__":
    from bench.environment import live_system, trigger_incident

    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    a = ap.parse_args()

    with live_system() as env:
        payload = trigger_incident(a.scenario)
        if payload is None:
            sys.exit("watcher never raised an alert; is the system running?")
        alert = format_alert(payload)
        print(alert, "\n")
        run_async(run_incident(alert, ask_human, print_step))
        print("\nchecking whether the system recovered...")
        print("recovered:", env.recovered())
