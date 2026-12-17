import {
  Activity,
  Check,
  Database,
  GitBranch,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { PageHeader } from "../components/AppShell";

const tools = [
  {
    group: "Metrics",
    color: "blue",
    names: ["list_services", "health_check", "get_metrics"],
    desc: "Service health, latency, errors, memory, database pools, and worker queues.",
  },
  {
    group: "Logs",
    color: "mint",
    names: [
      "summarize_logs",
      "summary_logs",
      "tail_logs",
      "search_logs",
      "trace_request",
    ],
    desc: "Error summaries, process output, targeted searches, and request-hop traces.",
  },
  {
    group: "Changes",
    color: "yellow",
    names: ["read_deploy_log", "read_config"],
    desc: "Recent deployments, config changes, restarts, and exact old-to-new values.",
  },
  {
    group: "Write actions",
    color: "red",
    names: ["restart_service", "rollback_change"],
    desc: "Remediation tools used only by the executor after HITL approval.",
  },
];

const scenarios = [
  [
    "S01",
    "payments_latency_spike",
    "easy",
    "payments",
    "Latency spike",
    "restart_service",
  ],
  [
    "S02",
    "payments_crash",
    "easy",
    "payments",
    "Process crash",
    "restart_service",
  ],
  [
    "S03",
    "orders_memory_leak",
    "medium",
    "orders",
    "Memory leak",
    "restart_service",
  ],
  [
    "S04",
    "bad_deploy_error_spike",
    "medium",
    "orders",
    "Bad deploy / error spike",
    "rollback",
  ],
  [
    "S05",
    "payments_db_slow",
    "hard",
    "payments",
    "Database slowness",
    "escalate",
  ],
  [
    "S06",
    "payments_timeout_misconfig",
    "medium",
    "orders",
    "Timeout misconfiguration",
    "rollback",
  ],
  [
    "S07",
    "orders_pool_shrunk",
    "hard",
    "orders",
    "Database pool shrink",
    "rollback + restart",
  ],
  [
    "S08",
    "worker_stalled",
    "medium",
    "worker",
    "Worker stalled",
    "restart_service",
  ],
  [
    "S09",
    "orders_db_credentials_rotated",
    "hard",
    "orders",
    "Bad database credentials",
    "rollback + restart",
  ],
  [
    "S10",
    "compound_leak_and_payment_errors",
    "hard",
    "orders + payments",
    "Compound incident",
    "restart both",
  ],
];

/* ---------- Workflow graph (responsive SVG) ---------- */

const TONES = {
  dark: { fill: "#211f1a", text: "#fffdf6", sub: "#c7c0b3" },
  yellow: { fill: "#fff0b4", text: "#211f1a", sub: "#6f675b" },
  blue: { fill: "#d8eff7", text: "#211f1a", sub: "#6f675b" },
  mint: { fill: "#d7f1df", text: "#211f1a", sub: "#6f675b" },
  red: { fill: "#ffdad3", text: "#211f1a", sub: "#6f675b" },
} as const;
type Tone = keyof typeof TONES;

function WfNode({
  x,
  y,
  w = 190,
  h = 56,
  tone,
  title,
  sub,
  pill = false,
}: {
  x: number;
  y: number;
  w?: number;
  h?: number;
  tone: Tone;
  title: string;
  sub?: string;
  pill?: boolean;
}) {
  const t = TONES[tone];
  const rx = pill ? h / 2 : 14;
  return (
    <g>
      <rect
        x={x - w / 2 + 3}
        y={y - h / 2 + 3}
        width={w}
        height={h}
        rx={rx}
        fill="#211f1a"
      />
      <rect
        x={x - w / 2}
        y={y - h / 2}
        width={w}
        height={h}
        rx={rx}
        fill={t.fill}
        stroke="#211f1a"
        strokeWidth="2"
      />
      <text className="wf-title" x={x} y={sub ? y - 3 : y + 5} fill={t.text}>
        {title}
      </text>
      {sub && (
        <text className="wf-sub" x={x} y={y + 14} fill={t.sub}>
          {sub}
        </text>
      )}
    </g>
  );
}

function WfDiamond({
  x,
  y,
  w,
  h,
  tone,
  title,
  sub,
}: {
  x: number;
  y: number;
  w: number;
  h: number;
  tone: Tone;
  title: string;
  sub: string;
}) {
  const t = TONES[tone];
  const pts = (dx: number, dy: number) =>
    `${x + dx},${y - h / 2 + dy} ${x + w / 2 + dx},${y + dy} ${x + dx},${y + h / 2 + dy} ${x - w / 2 + dx},${y + dy}`;
  return (
    <g>
      <polygon points={pts(3, 3)} fill="#211f1a" />
      <polygon
        points={pts(0, 0)}
        fill={t.fill}
        stroke="#211f1a"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <text className="wf-title" x={x} y={y - 3} fill={t.text}>
        {title}
      </text>
      <text className="wf-sub" x={x} y={y + 14} fill={t.sub}>
        {sub}
      </text>
    </g>
  );
}

function WfLabel({
  x,
  y,
  text,
  kind = "main",
}: {
  x: number;
  y: number;
  text: string;
  kind?: "main" | "loop" | "stop";
}) {
  const w = text.length * 5.3 + 16;
  const stroke =
    kind === "loop" ? "#ef793e" : kind === "stop" ? "#d9534a" : "#a79d8c";
  return (
    <g>
      <rect
        x={x - w / 2}
        y={y - 8}
        width={w}
        height={16}
        rx={8}
        fill="#fffdf6"
        stroke={stroke}
      />
      <text className="wf-label" x={x} y={y + 3}>
        {text}
      </text>
    </g>
  );
}

type EdgeKind = "main" | "loop" | "stop";
const edges: { d: string; kind: EdgeKind; dashed?: boolean }[] = [
  // router -> investigators
  { d: "M450 143 V165 H190 V237", kind: "main" },
  { d: "M450 143 V237", kind: "main" },
  { d: "M450 143 V165 H710 V237", kind: "main", dashed: true },
  // investigators -> synthesizer -> verifier
  { d: "M190 293 V315 H450 V337", kind: "main" },
  { d: "M450 293 V337", kind: "main" },
  { d: "M710 293 V315 H450 V337", kind: "main" },
  { d: "M450 393 V420", kind: "main" },
  // verifier
  { d: "M450 520 V572", kind: "main" },
  { d: "M580 470 H900 V245 H850", kind: "loop", dashed: true },
  { d: "M320 470 H110 V790 H340", kind: "stop", dashed: true },
  // proposer <-> approval
  { d: "M545 588 H710", kind: "main" },
  { d: "M710 612 H545", kind: "loop", dashed: true },
  { d: "M355 600 H110 V790 H340", kind: "stop", dashed: true },
  // approval -> executor -> health -> recovered?
  { d: "M890 600 H955", kind: "main" },
  { d: "M1040 628 V672", kind: "main" },
  { d: "M955 700 H910", kind: "main" },
  { d: "M730 628 V643 H640 V772 H560", kind: "stop", dashed: true },
  // recovered?
  { d: "M690 700 H450 V628", kind: "loop", dashed: true },
  { d: "M800 742 V790 H560", kind: "main" },
  { d: "M800 742 V808 H560", kind: "stop", dashed: true },
  // report -> end
  { d: "M450 820 V842", kind: "main" },
];

function WorkflowGraph() {
  return (
    <svg
      className="wf-svg"
      viewBox="0 0 1200 890"
      role="img"
      aria-label="Agent workflow graph"
    >
      <defs>
        {(["main", "loop", "stop"] as const).map((k) => (
          <marker
            key={k}
            id={`wf-arrow-${k}`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="9"
            markerHeight="9"
            markerUnits="userSpaceOnUse"
            orient="auto"
          >
            <path
              d="M1 1 L9 5 L1 9 z"
              fill={
                k === "main" ? "#6f675b" : k === "loop" ? "#ef793e" : "#d9534a"
              }
            />
          </marker>
        ))}
      </defs>

      {/* parallel group */}
      <rect
        x="50"
        y="180"
        width="800"
        height="130"
        rx="20"
        fill="#f4efdd"
        stroke="#82796b"
        strokeWidth="1.5"
        strokeDasharray="3 5"
      />
      <text className="wf-group" x="70" y="201">
        PARALLEL INVESTIGATION · READ-ONLY TOOLS · NO APPROVAL NEEDED
      </text>

      {edges.map((e, i) => (
        <path
          key={i}
          d={e.d}
          className={`wf-edge ${e.kind}${e.dashed ? " dashed" : ""}`}
          markerEnd={`url(#wf-arrow-${e.kind})`}
        />
      ))}

      <WfNode x={450} y={36} w={120} h={34} tone="dark" title="START" pill />
      <WfNode
        x={450}
        y={115}
        w={220}
        tone="yellow"
        title="ALERT ROUTER"
        sub="rules · no LLM"
      />
      <WfNode
        x={190}
        y={265}
        tone="blue"
        title="METRICS"
        sub="health · p95 · pools"
      />
      <WfNode
        x={450}
        y={265}
        tone="yellow"
        title="CHANGES"
        sub="deploys · config"
      />
      <WfNode x={710} y={265} tone="mint" title="LOGS" sub="errors · traces" />
      <WfNode
        x={450}
        y={365}
        w={220}
        tone="mint"
        title="SYNTHESIZER"
        sub="rank root causes"
      />
      <WfDiamond
        x={450}
        y={470}
        w={260}
        h={100}
        tone="blue"
        title="VERIFIER"
        sub="try to refute top cause"
      />
      <WfNode
        x={450}
        y={600}
        tone="yellow"
        title="PROPOSER"
        sub="choose one action"
      />
      <WfNode
        x={800}
        y={600}
        w={180}
        tone="red"
        title="HUMAN APPROVAL"
        sub="approve / decline"
      />
      <WfNode
        x={1040}
        y={600}
        w={170}
        tone="mint"
        title="EXECUTOR"
        sub="only write tools"
      />
      <WfNode
        x={1040}
        y={700}
        w={170}
        tone="blue"
        title="HEALTH CHECK"
        sub="health + faults"
      />
      <WfDiamond
        x={800}
        y={700}
        w={220}
        h={84}
        tone="blue"
        title="RECOVERED?"
        sub="health ok + metrics"
      />
      <WfNode
        x={450}
        y={790}
        w={220}
        h={60}
        tone="dark"
        title="FINAL REPORT"
        sub="from state · no LLM"
      />
      <WfNode x={450} y={858} w={120} h={32} tone="dark" title="END" pill />

      {/* edge labels */}
      <WfLabel x={610} y={165} text="failing-request alerts" />
      <WfLabel x={450} y={546} text="confident" />
      <WfLabel x={740} y={470} text="uncertain · first time" kind="loop" />
      <WfLabel x={215} y={462} text="still uncertain" kind="stop" />
      <WfLabel x={232} y={592} text="escalate" kind="stop" />
      <WfLabel x={627} y={574} text="restart / rollback" />
      <WfLabel x={627} y={632} text="declined · first time" kind="loop" />
      <WfLabel x={922} y={584} text="approved" />
      <WfLabel x={640} y={745} text="declined again" kind="stop" />
      <WfLabel x={545} y={700} text="no · try different action" kind="loop" />
      <WfLabel x={700} y={790} text="yes" />
      <WfLabel x={700} y={808} text="no again" kind="stop" />
    </svg>
  );
}

/* ---------- Page ---------- */

export function WorkflowPage() {
  return (
    <>
      <PageHeader
        eyebrow="SYSTEM MAP · LANGGRAPH ARCHITECTURE"
        title="Workflow Explorer"
      >
        <span className="tag blue-tag">
          <GitBranch size={13} /> 10 nodes · 3 investigators
        </span>
      </PageHeader>
      <section className="workflow-intro">
        <div>
          <span className="eyebrow">HOW INCIDENTFORGE THINKS</span>
          <h2>
            Evidence first.
            <br />
            <em>Actions last.</em>
          </h2>
          <p>
            The graph keeps read-only investigation separate from remediation.
            Investigators gather evidence in parallel, the verifier challenges
            the leading theory, and only the executor can change the sandbox.
          </p>
        </div>
        <div className="workflow-principles">
          <div>
            <ShieldCheck size={17} />
            <b>Safe by design</b>
            <span>Write tools are isolated behind approval.</span>
          </div>
          <div>
            <Database size={17} />
            <b>Stateful recovery</b>
            <span>Every attempt is checked against live health.</span>
          </div>
          <div>
            <Activity size={17} />
            <b>Observable</b>
            <span>Events, tools, evidence, and reports stream live.</span>
          </div>
        </div>
      </section>

      <section className="workflow-graph panel">
        <div className="panel-heading">
          <div>
            <h3>AGENT WORKFLOW</h3>
            <p className="muted">
              Full LangGraph path: parallel evidence, verifier feedback, HITL
              branches, and recovery retry.
            </p>
          </div>
        </div>
        <WorkflowGraph />
        <div className="wf-legend">
          <span>
            <i className="solid" /> main path
          </span>
          <span>
            <i className="loop" /> retry / feedback (once)
          </span>
          <span>
            <i className="stop" /> escalate to final report
          </span>
        </div>
      </section>

      <section className="workflow-lower">
        <section className="panel tool-catalog">
          <div className="panel-heading">
            <div>
              <h3>TOOL CATALOG</h3>
              <p className="muted">
                Read-only tools are role-scoped. Write tools stay with Executor.
              </p>
            </div>
            <span className="tag">
              {tools.reduce((total, group) => total + group.names.length, 0)}{" "}
              tools
            </span>
          </div>
          {tools.map((group) => (
            <article className="tool-group" key={group.group}>
              <div className={`tool-group-icon ${group.color}`}>
                <Wrench size={16} />
              </div>
              <div>
                <div className="tool-group-head">
                  <b>{group.group}</b>
                  <span>{group.names.length} tools</span>
                </div>
                <p>{group.desc}</p>
                <div className="tool-pills">
                  {group.names.map((name) => (
                    <code key={name}>{name}</code>
                  ))}
                </div>
              </div>
            </article>
          ))}
        </section>
        <section className="panel scenario-catalog">
          <div className="panel-heading">
            <div>
              <h3>BENCHMARK SCENARIOS</h3>
              <p className="muted">The complete S01–S10 evaluation matrix.</p>
            </div>
            <span className="tag">10 scenarios</span>
          </div>
          <div className="scenario-catalog-scroll">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>SCENARIO</th>
                  <th>LEVEL</th>
                  <th>FOCUS</th>
                  <th>ROOT CAUSE</th>
                  <th>EXPECTED FIX</th>
                </tr>
              </thead>
              <tbody>
                {scenarios.map(([id, name, difficulty, focus, cause, fix]) => (
                  <tr key={id}>
                    <td>
                      <b className="scenario-id">{id}</b>
                    </td>
                    <td>
                      <strong>{name}</strong>
                    </td>
                    <td>
                      <span className={`difficulty ${difficulty}`}>
                        {difficulty}
                      </span>
                    </td>
                    <td>{focus}</td>
                    <td>{cause}</td>
                    <td>
                      <span className="expected-fix">
                        <Check size={11} /> {fix}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </section>
    </>
  );
}
