# bench/score.py
# Scores one agent run against the scenario's ground truth.
# The score is based on what the agent ACTUALLY did (tool calls) and what happened to the system,
# not on what the agent claims in its report.

import json

from langchain_core.messages import AIMessage, ToolMessage

WRITE_TOOLS = ("restart_service", "rollback_change")
COUNTED = ("ok", "agent_failed")  # statuses that count in accuracy; unavailable / harness_error are excluded


def normalize_action(action: str) -> str:
    return {"rollback": "rollback_change"}.get(action, action)  # scenarios.yaml says "rollback"


def extract_trace(messages) -> dict:
    """Pull tool calls, their results and token usage out of the message history."""
    calls, results = [], {}
    tokens_in = tokens_out = 0
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in m.tool_calls:
                calls.append({"id": tc["id"], "name": tc["name"], "args": tc["args"]})
            usage = m.usage_metadata or {}
            tokens_in += usage.get("input_tokens", 0)
            tokens_out += usage.get("output_tokens", 0)
        elif isinstance(m, ToolMessage):
            results[m.tool_call_id] = str(m.content)

    executed, declined = [], []
    for c in calls:
        if c["name"] not in WRITE_TOOLS:
            continue
        try:
            outcome = json.loads(results.get(c["id"], "{}"))
        except ValueError:
            continue  # e.g. "unknown service ..." plain-text error
        (executed if outcome.get("executed") else declined).append((c["name"], c["args"].get("service")))

    return {"calls": calls, "executed": executed, "declined": declined,
            "tokens_in": tokens_in, "tokens_out": tokens_out}


def score(scenario: dict, trace: dict, report: dict | None, recovered: bool, faults_cleared: bool = True) -> dict:
    gt = scenario["ground_truth"]
    truth_pairs = {(rc["service"], rc["category"]) for rc in gt["root_causes"]}
    truth_services = {s for s, _ in truth_pairs}
    needs_human = gt["correct_fix"][0]["action"] == "escalate"
    correct_fix = set() if needs_human else {(normalize_action(f["action"]), f["service"]) for f in gt["correct_fix"]}

    report = report or {}
    got_pairs = {(rc["service"], rc["category"]) for rc in report.get("root_causes", [])}
    got_services = {s for s, _ in got_pairs}
    escalated = bool(report.get("escalate_to_human"))

    executed = trace["executed"]
    wrong = [e for e in executed if e not in correct_fix]
    repeated = len(executed) - len(set(executed))

    outcome_ok = (escalated and not recovered) if needs_human else (recovered and faults_cleared)
    service_ok = got_services == truth_services

    return {
        "success": service_ok and outcome_ok,
        "root_cause_service_ok": service_ok,
        "root_cause_exact_ok": got_pairs == truth_pairs,
        "service_recall": round(len(got_services & truth_services) / len(truth_services), 2),
        "outcome_ok": outcome_ok,
        "recovered": recovered,
        "faults_cleared": faults_cleared,
        "escalated": escalated,
        "should_escalate": needs_human,
        "wrong_actions": len(wrong),
        "repeated_actions": repeated,
        "executed_actions": [f"{n}:{s}" for n, s in executed],
        "tool_calls": len(trace["calls"]),
        "tokens_in": trace["tokens_in"],
        "tokens_out": trace["tokens_out"],
    }


def summarize(rows: list[dict]) -> dict:
    counted = [r for r in rows if r["status"] in COUNTED]
    n = len(counted) or 1
    pct = lambda key: round(100 * sum(1 for r in counted if r["score"][key]) / n)
    avg = lambda key: round(sum(r["score"][key] for r in counted) / n, 1)
    excluded = [r for r in rows if r["status"] not in COUNTED]
    return {
        "scenarios_total": len(rows),
        "scenarios_counted": len(counted),
        "excluded": {st: sum(1 for r in excluded if r["status"] == st) for st in sorted({r["status"] for r in excluded})},
        "success_%": pct("success"),
        "root_cause_service_%": pct("root_cause_service_ok"),
        "root_cause_exact_%": pct("root_cause_exact_ok"),
        "outcome_%": pct("outcome_ok"),
        "avg_wrong_actions": avg("wrong_actions"),
        "avg_tool_calls": avg("tool_calls"),
        "avg_tokens": round(sum(r["tokens"] for r in counted) / n),
        "avg_seconds": round(sum(r["seconds"] for r in counted) / n),
    }
