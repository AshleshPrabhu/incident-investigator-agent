import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Download, RefreshCcw } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { incidentforgeApi } from "../api";
import { Button, PageHeader, Stat } from "../components/AppShell";

function downloadText(filename: string, content: string, mime = "text/plain") {
  const blob = new Blob([content], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function exportResult(current: any) {
  const graph = current?.state ?? {};
  const report = graph.report ?? current?.report ?? {};
  const lines = [
    "# IncidentForge Investigation Report",
    "",
    `Run: ${current?.run_id ?? "unknown"}`,
    `Status: ${current?.status ?? "unknown"}`,
    "",
    "## Root cause",
    JSON.stringify(report.root_causes ?? [], null, 2),
    "",
    "## Summary",
    report.summary ?? "No summary available.",
    "",
    "## Evidence by investigator",
    JSON.stringify(graph.findings ?? [], null, 2),
    "",
    "## Actions taken",
    JSON.stringify(graph.executed ?? [], null, 2),
    "",
    "## Recovery",
    JSON.stringify(
      { recovered: graph.recovered, recovery: graph.recovery },
      null,
      2,
    ),
    "",
    "## Verifier",
    graph.verdict?.reason ?? "No verifier result recorded.",
    "",
    "## Escalation",
    report.escalate_to_human
      ? (report.escalation_reason ?? "Human follow-up required.")
      : "No escalation required.",
  ];
  downloadText(
    `incidentforge-${current?.run_id ?? "report"}.md`,
    lines.join("\n"),
  );
}

function exportBenchmarks(aggregateRows: any[], scenarioRows: any[]) {
  const escape = (value: unknown) =>
    `"${String(value ?? "").replaceAll('"', '""')}"`;
  const rows = [
    [
      "record_type",
      "label",
      "scenario",
      "status",
      "success",
      "root_cause",
      "outcome",
      "tokens",
      "seconds",
    ],
    ...aggregateRows.map((row) => [
      "aggregate",
      row.label,
      "",
      "",
      `${row.success}%`,
      `${row.rootCause}%`,
      `${row.outcome}%`,
      row.tokens,
      row.seconds,
    ]),
    ...scenarioRows.map((row) => [
      "scenario",
      row.label,
      row.scenario,
      row.status,
      row.score?.success == null ? "" : row.score.success ? "YES" : "NO",
      row.got ?? "",
      row.score?.outcome_ok == null ? "" : row.score.outcome_ok ? "YES" : "NO",
      row.tokens ?? "",
      "",
    ]),
  ];
  downloadText(
    "incidentforge-benchmarks.csv",
    rows.map((row) => row.map(escape).join(",")).join("\n"),
    "text/csv",
  );
}

export function ResultsPage({
  runId,
  state,
  onRerun,
}: {
  runId: string | null;
  state: any;
  onRerun: () => void;
}) {
  const [loaded, setLoaded] = useState(state);
  useEffect(() => {
    if (runId)
      incidentforgeApi
        .getRun(runId)
        .then(setLoaded)
        .catch(() => {});
  }, [runId]);
  const current = loaded ?? state;
  const graph = current?.state ?? {};
  const report = graph.report ?? current?.report;
  const findings = Array.isArray(graph.findings) ? graph.findings : [];
  const executed = Array.isArray(graph.executed) ? graph.executed : [];
  const hypotheses = Array.isArray(graph.hypotheses) ? graph.hypotheses : [];
  const verifier = graph.verdict;
  const proposal = graph.proposal ?? graph.proposed_action;
  return (
    <>
      <PageHeader
        eyebrow={
          current?.run_id
            ? `RUN ${current.run_id} · SERVER STATE`
            : "NO COMPLETED RUN"
        }
        title="Results"
      >
        <Button onClick={() => exportResult(current)}>
          <Download size={15} /> Export report
        </Button>
        <Button dark onClick={onRerun}>
          <RefreshCcw size={15} /> Re-run
        </Button>
      </PageHeader>
      <section className="result-hero">
        <div>
          <span className="eyebrow">ROOT CAUSE</span>
          <h2>
            {report?.root_causes?.[0]
              ? `${report.root_causes[0].service} · ${report.root_causes[0].category}`.toUpperCase()
              : "WAITING FOR REPORT"}
          </h2>
          <p>
            {report?.summary ??
              "Run a real investigation to populate this page from LangGraph state."}
          </p>
        </div>
      </section>
      <div className="result-stats">
        <Stat label="RESOLVED" value={String(report?.resolved ?? "—")} />
        <Stat
          label="ESCALATE"
          value={String(report?.escalate_to_human ?? "—")}
        />
        <Stat label="RECOVERED" value={String(graph.recovered ?? "—")} />
        <Stat label="FIX ATTEMPTS" value={String(graph.fix_attempts ?? "—")} />
      </div>
      <div className="results-grid">
        <section className="panel evidence-panel result-scroll">
          <h3>EVIDENCE BY INVESTIGATOR</h3>
          {findings.length ? (
            findings.map((finding: any, index: number) => (
              <div
                className="evidence-item"
                key={`${finding.investigator}-${index}`}
              >
                <span>
                  {String(finding.investigator ?? "INVESTIGATOR").toUpperCase()}
                </span>
                <p>{finding.summary}</p>
                {(finding.evidence ?? []).map((fact: string, i: number) => (
                  <small key={i}>
                    • {fact}
                    <br />
                  </small>
                ))}
              </div>
            ))
          ) : (
            <p className="muted">No investigator findings in this run state.</p>
          )}
        </section>
        <section className="panel actions-panel result-scroll">
          <h3>ACTIONS TAKEN</h3>
          {proposal && (
            <div className="proposal-card">
              <span>PROPOSED REMEDIATION</span>
              <b>
                {proposal.action ?? "—"} · {proposal.service ?? "—"}
              </b>
              <p>
                {proposal.reason ??
                  proposal.rationale ??
                  "Action selected by the proposer after verification."}
              </p>
            </div>
          )}
          {executed.length ? (
            executed.map((action: any, index: number) => (
              <div className="action-item" key={index}>
                <span>
                  <Check size={12} />
                </span>
                <b>
                  {action.action} · {action.service}
                </b>
                <small>
                  {action.ok ? "succeeded" : "failed"}
                  {action.reason ? ` · ${action.reason}` : ""}
                </small>
              </div>
            ))
          ) : (
            <p className="muted">No write actions executed.</p>
          )}
          <div className="recovery-summary">
            <b>RECOVERY VALIDATION</b>
            <span className={graph.recovered ? "ok" : "bad"}>
              {graph.recovered ? "RECOVERED" : "NOT RECOVERED"}
            </span>
            <p>
              {graph.recovery?.problems?.join("; ") ||
                "Post-action health checks completed."}
            </p>
          </div>
          <h3 className="result-subheading">VERIFIER</h3>
          <p className="muted">
            {verifier?.reason ?? "No verifier result recorded."}
          </p>
        </section>
        <section className="wrong-panel result-scroll">
          <h3>ROOT-CAUSE HYPOTHESES</h3>
          {hypotheses.length ? (
            hypotheses.map((hypothesis: any, index: number) => (
              <div className="evidence-item" key={index}>
                <span>
                  {Math.round((hypothesis.confidence ?? 0) * 100)}% CONFIDENCE
                </span>
                <p>
                  <b>
                    {hypothesis.service} · {hypothesis.category}
                  </b>
                  <br />
                  {hypothesis.evidence}
                </p>
              </div>
            ))
          ) : (
            <p>No hypotheses recorded.</p>
          )}
        </section>
      </div>
      <section className="panel report-panel result-report">
        <div className="panel-heading">
          <h3>FINAL REPORT</h3>
          <span className="muted mono">Generated by LangGraph</span>
        </div>
        <p>{report?.summary ?? "No final report yet."}</p>
        <p>
          <b>Escalation:</b>{" "}
          {report?.escalate_to_human
            ? (report?.escalation_reason ?? "Human follow-up required.")
            : "No escalation required."}
        </p>
        <p>
          <b>Actions:</b> {(report?.actions_taken ?? []).join("; ") || "None"}
        </p>
      </section>
    </>
  );
}

export function BenchmarksPage() {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    incidentforgeApi
      .benchmarks()
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);
  const aggregateRows = useMemo(
    () =>
      Object.entries(data?.aggregates ?? {}).map(
        ([label, summary]: [string, any]) => ({
          label,
          success: Number(summary["success_%"] ?? 0),
          rootCause: Number(summary["root_cause_exact_%"] ?? 0),
          outcome: Number(summary["outcome_%"] ?? 0),
          tokens: Number(summary.avg_tokens ?? 0),
          seconds: Number(summary.avg_seconds ?? 0),
        }),
      ),
    [data],
  );
  const scenarioRows = (data?.scenarios ?? [])
    .slice()
    .sort((a: any, b: any) =>
      `${a.label}-${a.scenario}`.localeCompare(`${b.label}-${b.scenario}`),
    );
  return (
    <>
      <PageHeader eyebrow="SAVED BENCHMARK ARTIFACTS" title="Benchmark Lab">
        <Button onClick={() => exportBenchmarks(aggregateRows, scenarioRows)}>
          <Download size={15} /> Export CSV
        </Button>
      </PageHeader>
      {error && (
        <div className="limit-banner">
          <AlertTriangle size={18} />
          <p>{error}</p>
        </div>
      )}
      <div className="benchmark-stats">
        {aggregateRows.slice(-5).map((row) => (
          <div className="benchmark-stat" key={row.label}>
            <small>{row.label}</small>
            <strong>
              {row.success}% <span>SUCCESS</span>
            </strong>
            <p>
              Exact root cause {row.rootCause}% · {row.tokens.toLocaleString()}{" "}
              avg tokens
            </p>
          </div>
        ))}
      </div>
      <div className="benchmark-grid">
        <section className="panel benchmark-chart">
          <div className="panel-heading">
            <div>
              <h3>RUN COMPARISON</h3>
              <p className="muted">
                Real summaries from bench/results/*/summary.json
              </p>
            </div>
          </div>
          {aggregateRows.length ? (
            <ResponsiveContainer width="100%" height={310}>
              <BarChart data={aggregateRows}>
                <CartesianGrid vertical={false} stroke="#e7e0ce" />
                <XAxis dataKey="label" tick={{ fontSize: 10 }} />
                <YAxis domain={[0, 100]} />
                <Tooltip />
                <Bar dataKey="success" name="Success %" fill="#ffc83d" />
                <Bar
                  dataKey="rootCause"
                  name="Exact root cause %"
                  fill="#56c493"
                />
                <Bar dataKey="outcome" name="Outcome %" fill="#a9d9eb" />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <p className="muted">No benchmark summary files found.</p>
          )}
        </section>
        <section className="panel scenario-list">
          <div className="panel-heading">
            <h3>RUNS FOUND</h3>
            <span className="tag">{aggregateRows.length}</span>
          </div>
          {aggregateRows.map((row) => (
            <label key={row.label}>
              <b>{row.label}</b>
              <span>
                {row.success}% success · {row.seconds}s avg
              </span>
            </label>
          ))}
        </section>
      </div>
      <section className="panel run-table">
        <div className="panel-heading">
          <h3>SCENARIO RESULTS</h3>
          <span className="muted">{scenarioRows.length} backend records</span>
        </div>
        {!scenarioRows.length ? (
          <p className="muted">
            No scenario JSON artifacts were found in bench/results.
          </p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>LABEL</th>
                <th>SCENARIO</th>
                <th>STATUS</th>
                <th>SUCCESS</th>
                <th>ROOT CAUSE</th>
                <th>TOKENS</th>
              </tr>
            </thead>
            <tbody>
              {scenarioRows.map((row: any, i: number) => (
                <tr key={i}>
                  <td>{row.label}</td>
                  <td>{row.scenario ?? "—"}</td>
                  <td>{row.status ?? "—"}</td>
                  <td className={row.score?.success ? "ok" : "bad"}>
                    {row.score?.success == null
                      ? "—"
                      : row.score.success
                        ? "YES"
                        : "NO"}
                  </td>
                  <td>
                    {row.got ?? "—"} / {row.truth ?? "—"}
                  </td>
                  <td>
                    {(row.tokens ?? row.score?.tokens_in ?? 0).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
