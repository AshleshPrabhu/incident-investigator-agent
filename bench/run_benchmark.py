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
RESUME_KEYS = ("model", "reasoning_effort", "max_tool_calls", "rps", "system_prompt_sha1", "scenarios_sha1", "dry_run")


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
    """Replace the LLM with a scripted agent so the whole pipeline can be tested for free."""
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
                    "args": {"service": fix["service"], "reason": "oracle"}, "id": f"w{i}"}]))
    steps.append(AIMessage(content="Final summary of the investigation and what I did. " * 4))
    needs_human = gt["correct_fix"][0]["action"] == "escalate"
    b.llm_with_tools = GenericFakeChatModel(messages=iter(steps))

    if simulate_daily_limit:  
        import groq, httpx

        class DailyCap:
            async def ainvoke(self, _m):
                req = httpx.Request("POST", "https://api.groq.com/x")
                raise groq.RateLimitError("Rate limit reached on tokens per day (TPD): Limit 200000",
                                          response=httpx.Response(429, request=req), body=None)

        b.llm_with_tools = DailyCap()

    class FakeReport:
        async def ainvoke(self, _m):
            return b.IncidentReport(
                root_causes=[b.RootCause(service=s, category=c, evidence="oracle") for s, c in pairs],
                summary="dry run", resolved=mode == "oracle" and not needs_human,
                escalate_to_human=(mode == "oracle" and needs_human) or mode == "lazy")

    b.report_llm = FakeReport()
    b.throttle.tpm = 0


def load_rows(out: Path) -> dict:
    return {p.stem: json.loads(p.read_text()) for p in out.glob("*.json") if re.fullmatch(r"S\d+", p.stem)}


def write_report(out: Path, rows: list[dict], meta: dict) -> dict:
    summary = scoring.summarize(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    L = [f"# Benchmark: {meta['label']}\n",
         f"model: {meta['model']} | reasoning: {meta['reasoning_effort']} | max tool calls: {meta['max_tool_calls']} | "
         f"traffic: {meta['rps']} rps | started: {meta['started']}\n",
         "## Summary\n", "| metric | value |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in summary.items()]
    L += ["\n## Per scenario\n",
          "| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["scenario"]):
        sc = r["score"]
        L.append(f"| {r['scenario']} | {r['difficulty']} | {r['status']} | {sc['success'] if sc else '-'} | "
                 f"{r['got']} / {r['truth']} | {sc['recovered'] if sc else '-'} | {sc['wrong_actions'] if sc else '-'} | "
                 f"{len(r['tool_trace'])} | {r['tokens']} | {r['seconds']} | {r['llm_retries']} | {r['throttle_wait_s']} |")
    bad = [r for r in rows if r["status"] not in scoring.COUNTED]
    if bad:
        L += ["\n## Excluded runs (not counted in the numbers; re-run with --resume)\n"]
        L += [f"- {r['scenario']} [{r['status']}]: {r['reason']}" for r in bad]
    (out / "report.md").write_text("\n".join(L), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--label", required=True, help="name of this run, e.g. baseline")
    ap.add_argument("--dry-run", choices=["oracle", "lazy"])
    ap.add_argument("--cooldown", type=float, default=30, help="seconds between scenarios (rate limits)")
    ap.add_argument("--rps", type=float, default=3)
    ap.add_argument("--recover-timeout", type=float, default=120, help="seconds to wait for the watcher to declare recovery after the agent finishes")
    ap.add_argument("--token-budget", type=int, default=0, help="stop starting new scenarios after this many tokens (0 = off)")
    ap.add_argument("--resume", action="store_true", help="skip finished scenarios; re-run unavailable / harness_error ones")
    ap.add_argument("--force-resume", action="store_true")
    ap.add_argument("--simulate-daily-limit-at", default=None, help="TEST ONLY (needs --dry-run): act like the Groq daily cap on this scenario")
    a = ap.parse_args()

    if a.dry_run:
        os.environ.setdefault("GROQ_API_KEY", "dummy")
    import agent.baseline_backend as b
    from agent.run_baseline import format_alert, partial_state, run_incident
    from chaos import injector

    scenarios = [s for s in injector.load_scenarios() if not a.ids or s["id"] in a.ids]
    out = OUT_DIR / a.label
    out.mkdir(parents=True, exist_ok=True)
    rows = load_rows(out)

    meta = {"label": a.label, "started": datetime.now().isoformat(timespec="seconds"),
            "model": getattr(b.llm, "model_name", "unknown"), "reasoning_effort": os.getenv("REASONING_EFFORT", "low"),
            "max_tool_calls": b.MAX_TOOL_CALLS, "rps": a.rps, "tpm": b.TPM, "dry_run": a.dry_run,
            "system_prompt_sha1": sha(b.SYSTEM_PROMPT),
            "scenarios_sha1": sha(injector.SCENARIO_FILE.read_text(encoding="utf-8"))}
    meta_path = out / "run_meta.json"
    if a.resume and meta_path.exists():
        old = json.loads(meta_path.read_text())
        diff = [k for k in RESUME_KEYS if old.get(k) != meta.get(k)]
        if diff and not a.force_resume:
            sys.exit("Cannot --resume: settings differ from the saved run, so old and new results would be mixed:\n  "
                     + "\n  ".join(f"{k}: saved={old.get(k)!r} now={meta.get(k)!r}" for k in diff)
                     + "\nUse the same settings, a new --label, or --force-resume.")
        meta["started"] = old.get("started", meta["started"])
    elif not a.resume and any(s["id"] in rows for s in scenarios):
        sys.exit(f"{out} already has results. Use --resume to continue, or choose a new --label.")
    meta_path.write_text(json.dumps(meta, indent=2))

    stopped, used_now = None, 0
    with live_system(rps=a.rps) as env:
        try:
            for sc in scenarios:
                old_row = rows.get(sc["id"])
                if a.resume and old_row and old_row["status"] in scoring.COUNTED:
                    print(f"== {sc['id']} cached ({old_row['status']})"); continue
                if a.token_budget and used_now >= a.token_budget:
                    stopped = f"token budget {a.token_budget} reached"; break

                print(f"== {sc['id']} {sc['name']}", flush=True)
                payload = trigger_incident(sc["id"])
                if payload is None:
                    print("   no alert raised -> skipped"); continue
                if a.dry_run:
                    install_dry_run_agent(a.dry_run, sc, a.simulate_daily_limit_at == sc["id"])

                thread_id, reason, fatal = f"{a.label}-{sc['id']}-{int(time.time())}", None, False
                b.reset_llm_stats()
                t0 = time.time()
                try:
                    state, status = run_async_incident(run_incident, format_alert(payload), thread_id), "ok"
                except Exception as exc: 
                    status, reason = classify_failure(exc), f"{type(exc).__name__}: {exc}"[:300]
                    fatal = getattr(exc, "fatal", False)
                    state = b.run_async(partial_state(thread_id))  
                seconds = round(time.time() - t0)

                trace = scoring.extract_trace(state.get("messages", []))
                result = None
                if status in scoring.COUNTED:
                    result = scoring.score(
                        sc,
                        trace,
                        state.get("report"),
                        env.recovered(timeout=a.recover_timeout, incident_id=payload.get("incident_id")),
                        faults_cleared=not injector.active_root_causes(),
                    )
                used_now += trace["tokens_in"] + trace["tokens_out"]
                rep = (state.get("report") or {}).get("root_causes", [])
                row = {"scenario": sc["id"], "name": sc["name"], "difficulty": sc["difficulty"], "status": status,
                       "reason": reason, "seconds": seconds, "score": result,
                       "tokens": trace["tokens_in"] + trace["tokens_out"],
                       "llm_retries": b.llm_stats["retries"], "throttle_wait_s": round(b.llm_stats["waited_s"]),
                       "truth": ",".join(f"{r['service']}:{r['category']}" for r in sc["ground_truth"]["root_causes"]),
                       "got": ",".join(f"{r['service']}:{r['category']}" for r in rep) or "-",
                       "report": state.get("report"),
                       "final_state": snapshot(), 
                       "transcript": [
                           {"type": m.type,
                            "content": (m.content if isinstance(m.content, str) else str(m.content))[:700],
                            "tool_calls": [f"{c['name']}({c['args']})" for c in getattr(m, "tool_calls", [])]}
                           for m in state.get("messages", [])],
                       "tool_trace": [f"{c['name']}({c['args']})" for c in trace["calls"]]}
                rows[sc["id"]] = row
                (out / f"{sc['id']}.json").write_text(json.dumps(row, indent=2, default=str))
                print(f"   {status}"
                      + (f" success={result['success']} recovered={result['recovered']} faults_cleared={result['faults_cleared']} wrong_actions={result['wrong_actions']}" if result else f" ({reason})")
                      + f" calls={len(trace['calls'])} tokens={row['tokens']} retries={row['llm_retries']} wait={row['throttle_wait_s']}s", flush=True)
                if fatal:
                    stopped = f"provider problem, retrying now is pointless: {reason}"; break
                time.sleep(0 if a.dry_run else a.cooldown)
        except KeyboardInterrupt:
            stopped = "interrupted (everything finished so far is saved)"

    summary = write_report(out, list(rows.values()), meta)
    print("\nSUMMARY", json.dumps(summary))
    print(f"report -> {out / 'report.md'}")
    if stopped or summary["excluded"]:
        print(f"\nRun incomplete: {stopped or 'some runs were excluded'}.\n"
              f"To continue:  python -m bench.run_benchmark --label {a.label} {' '.join(a.ids)} --resume")
        sys.exit(130 if stopped else 0)


def run_async_incident(run_incident, alert_text: str, thread_id: str) -> dict:
    from agent.baseline_backend import run_async
    return run_async(run_incident(alert_text, lambda _p: "yes", thread_id=thread_id))


if __name__ == "__main__":
    main()
