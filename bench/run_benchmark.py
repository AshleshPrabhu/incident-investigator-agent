import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from bench import score as scoring
from bench.environment import live_system, snapshot, trigger_incident

OUT_DIR = Path(__file__).parent / "results"
RESUME_KEYS = (
    "agent",
    "model",
    "reasoning_effort",
    "max_tool_calls",
    "rps",
    "system_prompt_sha1",
    "scenarios_sha1",
    "dry_run",
)


def sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def classify_failure(exc: Exception) -> str:
    from agent.baseline_backend import ProviderUnavailable
    from langgraph.errors import GraphRecursionError

    if isinstance(exc, ProviderUnavailable):
        return "unavailable"
    if isinstance(exc, GraphRecursionError):
        return "agent_failed"
    return "harness_error"


def install_dry_run_agent(mode: str, scenario: dict, simulate_daily_limit: bool = False):
    import agent.baseline_backend as b
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage

    gt = scenario["ground_truth"]
    steps = [AIMessage(content="", tool_calls=[{"name": "list_services", "args": {}, "id": "c1"}])]
    pairs = [(rc["service"], rc["category"]) for rc in gt["root_causes"]] if mode == "oracle" else []
    if mode == "oracle":
        for i, fix in enumerate(gt["correct_fix"]):
            if fix["action"] != "escalate":
                steps.append(AIMessage(content="", tool_calls=[{
                    "name": scoring.normalize_action(fix["action"]),
                    "args": {"service": fix["service"], "reason": "oracle"},
                    "id": f"w{i}",
                }]))
    steps.append(AIMessage(content="Final summary of the investigation and what I did. " * 4))
    needs_human = gt["correct_fix"][0]["action"] == "escalate"
    b.llm_with_tools = GenericFakeChatModel(messages=iter(steps))

    if simulate_daily_limit:
        import groq
        import httpx

        class DailyCap:
            async def ainvoke(self, _message):
                request = httpx.Request("POST", "https://api.groq.com/x")
                raise groq.RateLimitError(
                    "Rate limit reached on tokens per day (TPD): Limit 200000",
                    response=httpx.Response(429, request=request),
                    body=None,
                )

        b.llm_with_tools = DailyCap()

    class FakeReport:
        async def ainvoke(self, _message):
            return b.IncidentReport(
                root_causes=[b.RootCause(service=s, category=c, evidence="oracle") for s, c in pairs],
                summary="dry run",
                resolved=mode == "oracle" and not needs_human,
                escalate_to_human=(mode == "oracle" and needs_human) or mode == "lazy",
            )

    b.report_llm = FakeReport()
    b.throttle.tpm = 0


def load_rows(out: Path) -> dict:
    return {
        p.stem: json.loads(p.read_text())
        for p in out.glob("*.json")
        if re.fullmatch(r"S\d+", p.stem)
    }


def reset_llm_stats(backend, baseline_backend):
    reset = getattr(backend, "reset_llm_stats", None)
    if callable(reset):
        reset()
        return
    reset = getattr(baseline_backend, "reset_llm_stats", None)
    if callable(reset):
        reset()


def llm_stats_for(backend, baseline_backend):
    return getattr(backend, "llm_stats", getattr(baseline_backend, "llm_stats", None))


def write_report(out: Path, rows: list[dict], meta: dict) -> dict:
    summary = scoring.summarize(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    lines = [
        f"# Benchmark: {meta['label']}\n",
        f"agent: {meta['agent']} | model: {meta['model']} | reasoning: {meta['reasoning_effort']} | "
        f"max tool calls: {meta['max_tool_calls']} | traffic: {meta['rps']} rps | started: {meta['started']}\n",
        "## Summary\n",
        "| metric | value |",
        "|---|---|",
    ]
    lines += [f"| {key} | {value} |" for key, value in summary.items()]
    lines += [
        "\n## Per scenario\n",
        "| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in sorted(rows, key=lambda item: item["scenario"]):
        score = row["score"]
        lines.append(
            f"| {row['scenario']} | {row['difficulty']} | {row['status']} | "
            f"{score['success'] if score else '-'} | {row['got']} / {row['truth']} | "
            f"{score['recovered'] if score else '-'} | {score['wrong_actions'] if score else '-'} | "
            f"{len(row['tool_trace'])} | {row['tokens']} | {row['seconds']} | "
            f"{row['llm_retries']} | {row['throttle_wait_s']} |"
        )
    bad = [row for row in rows if row["status"] not in scoring.COUNTED]
    if bad:
        lines += ["\n## Excluded runs (not counted in the numbers; re-run with --resume)\n"]
        lines += [f"- {row['scenario']} [{row['status']}]: {row['reason']}" for row in bad]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return summary


def _multi_state(thread_id: str) -> dict:
    """Read the final state from the multi-agent graph checkpointer."""
    import agent.multi_backend as multi

    snapshot_value = multi.chatbot.get_state({"configurable": {"thread_id": thread_id}})
    return dict(snapshot_value.values)


async def _run_multi_graph(payload: dict, thread_id: str):
    """Run the multi graph directly so benchmark scoring receives its final state."""
    import agent.multi_backend as multi
    from agent.run_baseline import format_alert
    from langgraph.types import Command

    inputs = {
        "alerts": payload.get("alerts", []),
        "alert_text": format_alert(payload),
        "messages": [],
        "findings": [],
        "hypotheses": [],
        "executed": [],
        "tried": [],
        "report": None,
        "recovered": None,
    }
    config = {"configurable": {"thread_id": thread_id}}
    next_input = inputs
    while True:
        interrupted = False
        async for update in multi.chatbot.astream(next_input, config=config, stream_mode="updates"):
            if "__interrupt__" in update:
                interrupted = True
        if not interrupted:
            break
        next_input = Command(resume="yes")
    return _multi_state(thread_id)


def run_async_incident(agent_name: str, payload: dict, thread_id: str, alert_text: str) -> dict:
    from agent.baseline_backend import run_async

    if agent_name == "multi":
        return run_async(_run_multi_graph(payload, thread_id))

    from agent.run_baseline import run_incident
    return run_async(run_incident(alert_text, lambda _prompt: "yes", thread_id=thread_id))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--label", required=True, help="name of this run, e.g. baseline_heldout")
    parser.add_argument("--agent", choices=["baseline", "multi"], default="baseline")
    parser.add_argument("--dry-run", choices=["oracle", "lazy"])
    parser.add_argument("--cooldown", type=float, default=30)
    parser.add_argument("--rps", type=float, default=3)
    parser.add_argument("--recover-timeout", type=float, default=120)
    parser.add_argument("--token-budget", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--force-resume", action="store_true")
    parser.add_argument("--simulate-daily-limit-at", default=None)
    args = parser.parse_args()

    if args.agent == "multi" and args.dry_run:
        parser.error("--dry-run is currently supported only with --agent baseline")
    if args.dry_run:
        os.environ.setdefault("GROQ_API_KEY", "dummy")

    import agent.baseline_backend as baseline
    from chaos import injector

    scenarios = [scenario for scenario in injector.load_scenarios() if not args.ids or scenario["id"] in args.ids]
    out = OUT_DIR / args.label
    out.mkdir(parents=True, exist_ok=True)
    rows = load_rows(out)

    if args.agent == "multi":
        import agent.multi_backend as backend
        prompt = getattr(backend, "SYNTH_SYSTEM", "")
        max_calls = sum(getattr(backend, "INVESTIGATOR_BUDGET", {}).values())
    else:
        backend = baseline
        prompt = backend.SYSTEM_PROMPT
        max_calls = backend.MAX_TOOL_CALLS

    meta = {
        "label": args.label,
        "agent": args.agent,
        "started": datetime.now().isoformat(timespec="seconds"),
        "model": getattr(backend.llm, "model_name", "unknown"),
        "reasoning_effort": os.getenv("REASONING_EFFORT", "low"),
        "max_tool_calls": max_calls,
        "rps": args.rps,
        "tpm": getattr(backend, "TPM", 0),
        "dry_run": args.dry_run,
        "system_prompt_sha1": sha(prompt),
        "scenarios_sha1": sha(injector.SCENARIO_FILE.read_text(encoding="utf-8")),
    }
    meta_path = out / "run_meta.json"
    if args.resume and meta_path.exists():
        old = json.loads(meta_path.read_text())
        diff = [key for key in RESUME_KEYS if old.get(key) != meta.get(key)]
        if diff and not args.force_resume:
            sys.exit(
                "Cannot --resume: settings differ from the saved run:\n  "
                + "\n  ".join(f"{key}: saved={old.get(key)!r} now={meta.get(key)!r}" for key in diff)
                + "\nUse the same settings, a new --label, or --force-resume."
            )
        meta["started"] = old.get("started", meta["started"])
    elif not args.resume and any(scenario["id"] in rows for scenario in scenarios):
        sys.exit(f"{out} already has results. Use --resume or choose a new label.")
    meta_path.write_text(json.dumps(meta, indent=2))

    stopped, used_now = None, 0
    with live_system(rps=args.rps) as env:
        try:
            for scenario in scenarios:
                old_row = rows.get(scenario["id"])
                if args.resume and old_row and old_row["status"] in scoring.COUNTED:
                    print(f"== {scenario['id']} cached ({old_row['status']})")
                    continue
                if args.token_budget and used_now >= args.token_budget:
                    stopped = f"token budget {args.token_budget} reached"
                    break

                print(f"== {scenario['id']} {scenario['name']}", flush=True)
                payload = trigger_incident(scenario["id"])
                if payload is None:
                    print("   no alert raised -> skipped")
                    continue
                if args.dry_run:
                    install_dry_run_agent(args.dry_run, scenario, args.simulate_daily_limit_at == scenario["id"])

                thread_id = f"{args.label}-{scenario['id']}-{int(time.time())}"
                reason, fatal = None, False
                reset_llm_stats(backend, baseline)
                started = time.time()
                try:
                    from agent.run_baseline import format_alert
                    alert_text = format_alert(payload)
                    state, status = run_async_incident(args.agent, payload, thread_id, alert_text), "ok"
                except Exception as exc:
                    status, reason = classify_failure(exc), f"{type(exc).__name__}: {exc}"[:500]
                    fatal = getattr(exc, "fatal", False)
                    state = {}
                seconds = round(time.time() - started)

                trace = scoring.extract_trace(state.get("messages", []))
                result = None
                if status in scoring.COUNTED:
                    result = scoring.score(
                        scenario,
                        trace,
                        state.get("report"),
                        env.recovered(timeout=args.recover_timeout, incident_id=payload.get("incident_id")),
                        faults_cleared=not injector.active_root_causes(),
                    )
                used_now += trace["tokens_in"] + trace["tokens_out"]
                report = state.get("report") or {}
                root_causes = report.get("root_causes", [])
                row = {
                    "scenario": scenario["id"],
                    "name": scenario["name"],
                    "difficulty": scenario["difficulty"],
                    "status": status,
                    "reason": reason,
                    "seconds": seconds,
                    "score": result,
                    "tokens": trace["tokens_in"] + trace["tokens_out"],
                    "llm_retries": llm_stats_for(backend, baseline)["retries"],
                    "throttle_wait_s": round(llm_stats_for(backend, baseline)["waited_s"]),
                    "truth": ",".join(f"{item['service']}:{item['category']}" for item in scenario["ground_truth"]["root_causes"]),
                    "got": ",".join(f"{item['service']}:{item['category']}" for item in root_causes) or "-",
                    "report": report,
                    "final_state": snapshot(),
                    "transcript": [
                        {
                            "type": message.type,
                            "content": (message.content if isinstance(message.content, str) else str(message.content))[:700],
                            "tool_calls": [f"{call['name']}({call['args']})" for call in getattr(message, "tool_calls", [])],
                        }
                        for message in state.get("messages", [])
                    ],
                    "tool_trace": [f"{call['name']}({call['args']})" for call in trace["calls"]],
                }
                rows[scenario["id"]] = row
                (out / f"{scenario['id']}.json").write_text(json.dumps(row, indent=2, default=str))
                print(
                    f"   {status}"
                    + (f" success={result['success']} recovered={result['recovered']} faults_cleared={result['faults_cleared']} wrong_actions={result['wrong_actions']}" if result else f" ({reason})")
                    + f" calls={len(trace['calls'])} tokens={row['tokens']} retries={row['llm_retries']} wait={row['throttle_wait_s']}s",
                    flush=True,
                )
                if fatal:
                    stopped = f"provider problem: {reason}"
                    break
                time.sleep(0 if args.dry_run else args.cooldown)
        except KeyboardInterrupt:
            stopped = "interrupted (completed results were saved)"

    summary = write_report(out, list(rows.values()), meta)
    print("\nSUMMARY", json.dumps(summary))
    print(f"report -> {out / 'report.md'}")
    if stopped or summary["excluded"]:
        print(f"\nRun incomplete: {stopped or 'some runs were excluded'}. Use --resume to continue.")


if __name__ == "__main__":
    main()
