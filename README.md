# Incident Investigator: an AI on-call engineer, with a benchmark

An LLM agent that gets paged when a small microservice system breaks. It investigates with read-only tools, finds the root cause, proposes a fix, **asks a human to approve it**, applies it, and checks that the system really recovered.

The repository also contains everything needed to measure that agent: a system that breaks on purpose, 10 fault scenarios with ground truth, an alert watcher, a scorer, recovery validation, and resume-safe benchmark reports. Two agents are compared: a **single-agent ReAct baseline** and a **multi-agent LangGraph workflow**.

---

## Table of contents

- [Architecture](#architecture)
  - [System under investigation](#system-under-investigation)
  - [Multi-agent LangGraph workflow](#multi-agent-langgraph-workflow)
  - [Design decisions](#design-decisions)
- [Results](#results)
  - [How success is scored](#how-success-is-scored)
  - [Per-scenario results](#per-scenario-results)
  - [Tuned and held-out breakdown](#tuned-and-held-out-breakdown)
  - [How to read these numbers](#how-to-read-these-numbers)
- [The benchmark](#the-benchmark)
- [Individual tests](#individual-tests)
- [Repository layout](#repository-layout)
- [Quick start](#quick-start)
- [Limitations](#limitations)
- [Tech stack](#tech-stack)

---

## Architecture

### System under investigation

```mermaid
flowchart LR
    T[traffic generator] --> API[api :8000]
    API --> O[orders :8001]
    O --> P[payments :8002]
    O --> DB[(Postgres on Neon)]
    P --> DB
    W[worker :8003] --> DB
    WD[alert watcher] -. polls health and metrics .-> API
    WD -. polls .-> O
    WD -. polls .-> P
    WD -. polls .-> W
    WD -- webhook: incident alert --> AG[agent]
    AG -- MCP tools --> MCP[MCP server]
    MCP -. reads logs, metrics, deploy log .-> API
    MCP -- approved restart / rollback --> SUP[supervisor]
```

Four small FastAPI services expose structured JSON logs, `/health`, and `/metrics`. A deploy/configuration log records changes. Request IDs follow a request across services. The watcher polls the services and sends an incident alert to the agent.

### Multi-agent LangGraph workflow

```mermaid
flowchart TD
    S([Start]) --> R["Alert Router<br/>rules, no LLM"]

    subgraph PAR["Parallel Investigation (read-only tools, run directly, no approval)"]
        M["Metrics Investigator"]
        C["Changes Investigator"]
        L["Logs Investigator"]
    end

    R --> M
    R --> C
    R -. "failing-request alerts" .-> L

    M --> SY["Synthesizer<br/>rank root causes"]
    C --> SY
    L --> SY

    SY --> V{"Verifier<br/>try to refute the top cause"}
    V -- "uncertain, first time" --> PAR
    V -- "still uncertain" --> FR
    V -- confident --> P["Proposer<br/>choose one action"]

    P -- "restart / rollback" --> A["Human Approval"]
    P -- escalate --> FR
    A -- approved --> E["Executor<br/>only node with write tools"]
    A -- "declined, first time" --> P
    A -- "declined again" --> FR

    E --> HC["Health Check"]
    HC --> RC{"Recovered?<br/>health ok + metrics normal"}
    RC -- yes --> FR["Final Report<br/>built from state, no LLM"]
    RC -- "no, first time: different action" --> P
    RC -- "no again" --> FR

    FR --> X([End])
```

### Design decisions

- **Tools live behind an MCP server.** The agent can use the exposed read-only tools and the two write tools, `restart_service` and `rollback_change`. Log tools take a service name rather than an arbitrary file path, and outputs are capped for token control.

- **Approval is enforced twice.** The graph pauses with LangGraph `interrupt()` for a human decision. The MCP server separately requires a valid, single-use approval slip bound to the action and service.

- **Read-only calls do not require approval.** Metrics, logs, health checks, deploy-log reads, and configuration reads run directly. Only restart and rollback enter the approval path.

- **The router is rule-based.** It always runs metrics and changes, adds logs for failing-request alerts, and expands focus to downstream dependencies. This costs no LLM tokens and routes the same way every run.

- **Recovery is verified, not assumed.** After a fix, the graph waits and checks health and metrics. A failed fix must use a different action or escalate. Repeating the same action is blocked.

- **The final report is built from graph state.** It records actions that actually ran and cannot claim an action that was never executed.

- **Windows process handling uses a supervisor.** Restarts go through a long-lived supervisor because processes started inside an MCP tool call can otherwise be terminated when the call ends.

- **Free-tier behavior is handled explicitly.** The runner supports token throttling, retry-after waits, daily-limit detection, resume-safe reports, and a token budget. Provider failures are excluded and rerun rather than scored as agent mistakes.

---

---

## Results

The final archive contains one completed run per scenario per agent. Both agents used `openai/gpt-oss-120b` through Groq, low reasoning effort, the same 3 requests/second traffic rate, the same scenario injector, and the same scorer. Every row in the four final reports has `status=ok`.**

| **Metric** | **Baseline (single agent)** | **Multi-agent graph** |
| --- | --- | --- |
| **Success** | **5 / 10** | **9 / 10** |
| **Held-out scenarios S06–S10** | **3 / 5** | **4 / 5** |
| **Tuned scenarios S01–S05** | **2 / 5** | **5 / 5** |
| **Root-cause service correct** | **8 / 10** | **10 / 10** |
| **Root-cause service and category correct** | **5 / 10** | **5 / 10** |
| **Average tokens per incident** | **24.5K** | **22.3K** |
| **Average tool calls** | **8.4** | **12.4** |
| **Average wall-clock seconds** | **86** | **165** |
| **Average wrong actions** | **0.2** | **0.2** |

### How success is scored

A run succeeds when the agent identifies the correct root-cause service and achieves the correct outcome. For a fixable fault, the watcher must see recovery and the injected fault must be cleared. For S05, whose ground truth requires escalation, the correct outcome is to escalate without claiming recovery. The category label, such as `latency` or `bad_config`, is scored separately as exact root-cause accuracy.

### Per-scenario results

| ID | Fault | Baseline | Multi-agent |
| --- | --- | --- | --- |
| S01 | Payments latency spike | Fail: wrong category, although recovery occurred | Pass: wrong category, recovery occurred |
| S02 | Payments crash | Pass: exact root cause and recovery | Pass: exact root cause and recovery |
| S03 | Orders memory leak | Fail: no root cause; fault remained | Pass: exact root cause and recovery |
| S04 | Bad deploy on orders | Fail: wrong category and one wrong action | Pass: exact root cause and recovery |
| S05 | Slow database, requires escalation | Fail: exact category but no recovery; one wrong action | Fail: wrong category, two wrong actions, no recovery |
| S06 | Payments timeout misconfiguration | Pass: exact root cause and recovery | Pass: exact root cause and recovery |
| S07 | Orders pool shrunk | Pass: exact root cause and recovery | Pass: wrong category, recovery occurred |
| S08 | Worker stalled | Pass: wrong category, recovery occurred | Pass: wrong category, recovery occurred |
| S09 | Orders database credentials rotated | Fail: exact category but not recovered | Pass: exact root cause and recovery |
| S10 | Compound leak and payment errors | Fail: wrong compound diagnosis and fault remained | Fail: wrong compound diagnosis; recovery signal was positive but fault remained |

### Tuned and held-out breakdown

The S01–S05 scenarios were used during development and prompt tuning. The S06–S10 scenarios are the fairer held-out comparison.

| Metric | Baseline S01–S05 | Multi S01–S05 | Baseline S06–S10 | Multi S06–S10 |
| --- | --- | --- | --- | --- |
| Success | 40% | 100% | 60% | 80% |
| Root-cause service | 80% | 100% | 80% | 100% |
| Exact root cause | 40% | 60% | 60% | 40% |
| Outcome/recovery | 40% | 100% | 60% | 80% |
| Average wrong actions | 0.4 | 0.4 | 0.0 | 0.0 |
| Average tool calls | 8.2 | 11.6 | 8.6 | 13.2 |
| Average tokens | 24,402 | 19,980 | 24,628 | 24,698 |
| Average seconds | 101 | 146 | 70 | 183 |

### How to read these numbers

- The sample is small: 10 scenarios and one run per scenario per agent. These results are evidence from a controlled benchmark, not a statistically conclusive production study.

- The held-out success gap is one scenario: 4/5 for multi-agent versus 3/5 for baseline.

- The two agents did not use identical prompts. The baseline reports use prompt hash `361f221b`; the multi-agent reports use `a3b104c5`. The baseline has a 15-call cap; the multi-agent graph has an 11-call investigator budget recorded by the runner.

- The multi-agent graph identified the correct service more often, but its exact category accuracy was the same overall as the baseline: 5/10.

- The multi-agent graph was slower and used more tool calls. Groq retry and throttle waits contributed to wall-clock time.

- S10 remains difficult for both agents because two faults must be separated and remediated.

---

---

## The benchmark

The target system is broken on purpose by a fault injector. Scenarios contain planted red herrings, such as unrelated deploys and a slow but harmless database. The agent receives alerts and tool results, but not the ground truth.

| ID | Fault | Difficulty | Correct fix |
| --- | --- | --- | --- |
| S01 | Payments latency spike | Easy | Restart payments |
| S02 | Payments crash | Easy | Restart payments |
| S03 | Orders memory leak | Medium | Restart orders |
| S04 | Bad deploy on orders | Medium | Roll back orders |
| S05 | Slow database exhausts payments' pool | Hard | Escalate to a human |
| S06 | Orders' payments timeout set to `0.001s` | Medium | Roll back orders |
| S07 | Orders database pool cut to 1 | Hard | Roll back, then restart orders |
| S08 | Worker stalled while checkout looks fine | Medium | Restart worker |
| S09 | Bad database URL after credential rotation | Hard | Roll back, then restart orders |
| S10 | Orders leak and payments errors together | Hard | Restart both affected services |

The scorer records root-cause service, root-cause category, recovery, fault clearance, wrong or repeated actions, tool calls, tokens, and seconds. The harness is separately validated by the chaos self-test, which injects scenarios, waits for alerts, applies correct fixes, and checks recovery.

---

## Individual tests

### Recovery regression

```bash
uv run python -m bench.test_recovery
```

Recorded result:

```md
recovery regression: PASS
```

### Baseline wiring and safety tests

```bash
uv run python -m agent.wiring_test
```

The recorded checks cover approval-once behavior, approved and declined restarts, invalid-service handling, tool-budget enforcement, per-minute retry, daily-limit failure, and preservation of partial traces.

### Multi-agent wiring tests

```bash
uv run python -m agent.multi_wiring_test
```

The checks cover rule-based routing, parallel investigators, verifier retry, escalation without approval, declined approvals, repeated-action blocking, and budget enforcement.

The `4 of 6` output is intentional. The test requests six calls with a four-call budget and expects only four calls to execute:

```md
only 4 of 6 requested calls executed: True (ran 4)
```

### Real Groq smoke testing

The workflow was tested against Groq rather than only against fake responses. A baseline S02 smoke test and a multi-agent S02 run both completed with the payments fault cleared and recovery confirmed. The multi-agent smoke test exercised the complete path:

```md
investigators -> synthesizer -> verifier -> proposer -> HITL approval -> executor -> recovery -> report
```

---

## Repository layout

```md
target_app/      the four services, process manager, supervisor, deploy log
chaos/           scenarios, fault injector, remediation, alert watcher, self-test
mcp_server/      MCP tools, safe log access, approval slips
agent/           baseline and multi-agent backends, runners, wiring tests
bench/           benchmark runner, scorer, environment helper
manage.py        start / stop / status / reset-faults
traffic.py       fake customer traffic
```

Important files:

```md
agent/baseline_backend.py
agent/run_baseline.py
agent/multi_backend.py
agent/run_multi.py
agent/wiring_test.py
agent/multi_wiring_test.py
bench/run_benchmark.py
bench/environment.py
bench/score.py
bench/test_recovery.py
```

---

## Quick start

```bash
uv sync
cp .env.example .env
# Set GROQ_API_KEY and DATABASE_URL in .env
uv run python -m target_app.init_db
```

Run free checks that do not consume LLM tokens:

```bash
uv run python -m chaos.selftest
uv run python -m bench.test_recovery
uv run python -m agent.wiring_test
uv run python -m agent.multi_wiring_test
uv run python -m bench.run_benchmark --label oracle --dry-run oracle S02
```

Run an agent interactively on one incident. The multi-agent runner asks for approval when a write action is proposed:

```bash
uv run python -m agent.run_baseline S01
uv run python -m agent.run_multi S01
```

Run one benchmark scenario through either backend:

```bash
uv run python -m bench.run_benchmark \
  --label baseline-s02 \
  --agent baseline \
  S02 \
  --cooldown 0 \
  --recover-timeout 120
```

```bash
uv run python -m bench.run_benchmark \
  --label multi-s02 \
  --agent multi \
  S02 \
  --cooldown 0 \
  --recover-timeout 120
```

The benchmark adapter uses the same multi-agent graph as `agent.run_multi` and automatically resumes the HITL interrupt with `yes` so the run can be scored unattended. The approval gate remains in the graph.

Run the tuned comparison:

```bash
uv run python -m bench.run_benchmark \
  --label baseline_tuned \
  --agent baseline \
  S01 S02 S03 S04 S05 \
  --token-budget 150000 \
  --resume
```

```bash
uv run python -m bench.run_benchmark \
  --label multi-tuned \
  --agent multi \
  S01 S02 S03 S04 S05 \
  --token-budget 150000 \
  --resume
```

Run the held-out comparison:

```bash
uv run python -m bench.run_benchmark \
  --label baseline_heldout \
  --agent baseline \
  S06 S07 S08 S09 S10 \
  --token-budget 150000 \
  --resume
```

```bash
uv run python -m bench.run_benchmark \
  --label multi-heldout \
  --agent multi \
  S06 S07 S08 S09 S10 \
  --token-budget 150000 \
  --resume
```

Results are written to `bench/results/<label>/` as `report.md`, `summary.json`, `run_meta.json`, and one JSON file per scenario containing the trace and final state.

### Resume behavior

Use the same label and `--resume` after a provider limit or interrupted run. Completed rows with `status=ok` are cached. Rows with `harness_error` or `unavailable` are rerun. A completed row with `success=False` is a valid benchmark result and is not rerun by `--resume`; use a new label for a fresh retry.

---

## Limitations

- The target system and faults are simulated. Real incidents contain more ambiguity and operational risk.

- The benchmark has 10 scenarios and one run per scenario per agent.

- Both agents use one model, `openai/gpt-oss-120b`, with low reasoning effort.

- The runs use Groq's free-tier limits, so provider throttling increases wall-clock time and can require resume.

- The baseline and multi-agent runs use different prompt hashes and call budgets. The comparison is a practical workflow comparison, not a perfectly controlled model ablation.

- Exact category labeling is weaker than service-level diagnosis for both agents.

- The compound S10 scenario remains unsolved by both workflows.

- There is no runbook retrieval or long-term incident memory yet.

---

---

## Tech stack

| Area | Technology | Role in the project |
|---|---|---|
| Language | Python 3.12 | Agent, benchmark, harness, and service implementation |
| Package and environment management | `uv` | Reproducible dependency installation and command execution |
| Agent orchestration | LangGraph | `StateGraph`, `Send`, subgraphs, checkpoints, and `interrupt()` for HITL |
| LLM framework | LangChain | Chat model integration, tool binding, structured outputs, and message state |
| Model provider | Groq | Runs `openai/gpt-oss-120b` for the real smoke tests and benchmark runs |
| Tool protocol | MCP | Exposes read-only investigation tools and approval-gated write tools |
| MCP implementation | FastMCP and `langchain-mcp-adapters` | Hosts tools and connects them to the agents |
| Services | FastAPI | Implements the simulated `api`, `orders`, `payments`, and `worker` services |
| Database | PostgreSQL on Neon | Stores service data and supports database fault scenarios |
| Database client | `psycopg` pool | Connection pooling and pool-exhaustion scenarios |
| HTTP and service checks | `httpx` | Health checks, traffic, watcher calls, and provider-facing HTTP behavior |
| Validation and schemas | Pydantic | Structured LLM outputs, incident reports, root causes, and tool arguments |
| Testing and reporting | `pytest`-style modules, JSON, Markdown | Wiring tests, recovery regression, traces, summaries, and reports |
| Diagrams | Mermaid | Architecture and workflow diagrams rendered by GitHub |
