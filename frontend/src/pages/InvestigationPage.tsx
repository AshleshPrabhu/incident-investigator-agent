import { useEffect, useRef } from "react";
import { Check, Pause, Play, Search, Square, X } from "lucide-react";
import { Button, PageHeader } from "../components/AppShell";
import type { IncidentEvent } from "../api";

const asList = (value: unknown): any[] => (Array.isArray(value) ? value : []);
const eventText = (event: IncidentEvent) => {
  const p = event.payload ?? {};
  if (event.type === "alert_detected")
    return `${asList(p.alerts).length} watcher alerts detected`;
  if (event.type === "tool_call")
    return p.raw
      ? String(p.raw)
      : `${p.name ?? "tool"}(${JSON.stringify(p.args ?? {})})`;
  if (event.type === "investigator_completed")
    return `${p.investigator ?? "investigator"} investigator completed`;
  if (event.type === "router_completed")
    return "Alert router classified the incident and selected investigators";
  if (event.type === "synthesis_completed")
    return "Synthesizer ranked root-cause hypotheses";
  if (event.type === "verification_completed")
    return `Verifier completed: ${p.verdict?.confident ? "confident" : "needs more evidence"}`;
  if (event.type === "proposal_created")
    return `Proposed ${p.proposal?.action ?? "remediation"} for ${p.proposal?.service ?? "the affected service"}`;
  if (event.type === "approval_required")
    return `Human approval ${p.approval_number ?? ""} required`;
  if (event.type === "approval_recorded")
    return `Approval recorded: ${p.approved ? "approved" : "declined"}`;
  if (event.type === "action_executed")
    return `${asList(p.executed).length} remediation action(s) executed`;
  if (event.type === "recovery_check" || event.type === "recovery_validated")
    return `Recovery ${p.recovered ? "validated" : "not yet validated"}`;
  if (event.type === "run_completed")
    return "Investigation completed and final report is ready";
  if (event.type === "run_failed" || event.type === "provider_limit")
    return String(p.message ?? "Run ended with an error");
  return p.message ? String(p.message) : event.type.replaceAll("_", " ");
};

export function InvestigationPage({
  runId,
  status,
  step,
  events,
  onApprove,
  onControl,
}: {
  runId: string | null;
  status: string;
  step: number;
  events: IncidentEvent[];
  onApprove: (d: "approve" | "reject" | "more_evidence") => void;
  onControl: (a: "pause" | "resume" | "stop") => void;
}) {
  const approvalRef = useRef<HTMLElement | null>(null);
  const required = events.filter((event) => event.type === "approval_required");
  const recorded = events.filter((event) => event.type === "approval_recorded");
  const pending = required.length > recorded.length;
  const activeApproval = required[required.length - 1];
  const approvalNumber = Number(
    activeApproval?.payload?.approval_number ?? required.length,
  );
  const alertEvent = events.find((event) => event.type === "alert_detected");
  const alerts = asList(alertEvent?.payload?.alerts);
  const tools = events.filter((event) => event.type === "tool_call");
  const investigators = events.filter(
    (event) => event.type === "investigator_completed",
  );
  const totalSteps = 12;
  const currentStep = Math.min(Math.max(step, 0), totalSteps);
  const terminal = [
    "completed",
    "stopped",
    "failed",
    "provider_limit",
  ].includes(status);
  useEffect(() => {
    if (pending && !terminal) {
      window.setTimeout(
        () =>
          approvalRef.current?.scrollIntoView({
            behavior: "smooth",
            block: "center",
          }),
        80,
      );
    }
  }, [pending, approvalNumber, terminal]);
  return (
    <>
      <PageHeader
        eyebrow={runId ? `RUN ${runId} · SERVER STREAM` : "NO ACTIVE RUN"}
        title="Live Investigation"
      >
        <span className={`run-state ${terminal ? "" : "running"}`}>
          <span />
          {terminal
            ? status
            : status === "awaiting_approval"
              ? `approval ${approvalNumber} pending`
              : `${status} · step ${currentStep}/${totalSteps}`}
        </span>
        {!terminal && (
          <>
            <Button
              onClick={() =>
                onControl(status === "paused" ? "resume" : "pause")
              }
            >
              {status === "paused" ? (
                <>
                  <Play size={15} /> Resume
                </>
              ) : (
                <>
                  <Pause size={15} /> Pause
                </>
              )}
            </Button>
            <Button dark onClick={() => onControl("stop")}>
              <Square size={13} /> Stop
            </Button>
          </>
        )}
      </PageHeader>
      <section className="progress-panel">
        <div className="progress-header">
          <b>Backend event stream</b>
          <strong>{Math.round((currentStep / totalSteps) * 100)}%</strong>
        </div>
        <div className="progress">
          <i
            style={{
              width: `${Math.max(4, (currentStep / totalSteps) * 100)}%`,
            }}
          />
        </div>
        <p className="muted">
          Workflow stage {currentStep} of {totalSteps}. Multiple approvals reuse
          the approval stage and are counted separately.
        </p>
        <p className="muted">
          SSE endpoint:{" "}
          <code>
            {runId ? `/api/incidentforge/runs/${runId}/events` : "waiting"}
          </code>
        </p>
      </section>
      <div className="investigation-grid">
        <section className="panel alerts-panel">
          <div className="panel-heading">
            <h3>ALERTS</h3>
            <span className="tag">{alerts.length || "—"} active</span>
          </div>
          <div className="scroll-stack">
            {!alerts.length && (
              <p className="muted">Waiting for watcher alerts...</p>
            )}
            {alerts.map((alert, index) => (
              <div
                className={`alert-box ${alert.severity === "critical" ? "critical" : alert.severity === "warning" ? "warning" : "info"}`}
                key={alert.alert_id ?? index}
              >
                <small>
                  {String(alert.severity ?? "info").toUpperCase()}{" "}
                  <time>{alert.rule ?? "watcher"}</time>
                </small>
                <b>{alert.summary ?? `${alert.service ?? "service"} alert`}</b>
                <p>{alert.service ?? "unknown service"}</p>
              </div>
            ))}
          </div>
        </section>
        <section className="panel flow-panel">
          <div className="panel-heading">
            <h3>AGENT FLOW</h3>
            <span className="muted">LangGraph updates</span>
          </div>
          <div className="flow-map">
            {[
              "Router",
              "Investigators",
              "Synthesis",
              "Verifier",
              "Approval",
              "Recovery",
            ].map((label, index) => (
              <div
                className={`flow-node ${currentStep > index * 2 ? "done" : ""}`}
                key={label}
              >
                {label} {currentStep > index * 2 && <Check size={13} />}
              </div>
            ))}
          </div>
        </section>
        <section className="panel calls-panel">
          <div className="panel-heading">
            <h3>TOOL CALLS</h3>
            <span>{tools.length}</span>
          </div>
          <div className="scroll-stack">
            {!tools.length && (
              <p className="muted">
                Tool calls will appear as investigators run.
              </p>
            )}
            {tools.map((event, index) => (
              <div className="call-line" key={`${event.ts}-${index}`}>
                <span />
                <time>{event.step ?? "--"}</time>
                <code title={eventText(event)}>
                  {event.payload?.raw
                    ? String(event.payload.raw)
                    : `${String(event.payload?.name ?? "tool")}(${JSON.stringify(event.payload?.args ?? {})})`}
                </code>
              </div>
            ))}
          </div>
        </section>
      </div>
      <section className="panel event-log-panel">
        <div className="panel-heading">
          <div>
            <h3>LIVE EVENT LOG</h3>
            <p className="muted">
              Every backend step, including alerts, investigators, approvals,
              actions, and recovery.
            </p>
          </div>
          <span className="tag">{events.length} events</span>
        </div>
        <div className="event-log-scroll">
          {events.length ? (
            events.map((event, index) => (
              <div
                className={`event-log-row ${event.type.includes("failed") || event.type === "provider_limit" ? "event-error" : ""}`}
                key={`${event.ts}-${index}`}
              >
                <span className="event-step">{event.step ?? "—"}</span>
                <b>{event.type.replaceAll("_", " ")}</b>
                <span>{eventText(event)}</span>
                <time>
                  {event.ts ? new Date(event.ts).toLocaleTimeString() : ""}
                </time>
              </div>
            ))
          ) : (
            <p className="muted">Waiting for backend events...</p>
          )}
        </div>
      </section>
      <section className="investigator-row">
        {["metrics", "logs", "changes"].map((role) => {
          const event = [...investigators]
            .reverse()
            .find((item) => item.payload?.investigator === role);
          const findings = asList(event?.payload?.findings);
          const finding = findings[0];
          return (
            <article className="investigator-card" key={role}>
              <div>
                <b>{role[0].toUpperCase() + role.slice(1)} investigator</b>
                <span className="tag blue-tag">
                  {event ? "completed" : "waiting"}
                </span>
              </div>
              <p>{finding?.summary ?? `No ${role} evidence received yet.`}</p>
              {asList(finding?.evidence)
                .slice(0, 3)
                .map((fact, index) => (
                  <div className="call-line" key={index}>
                    <span />
                    <time>evidence</time>
                    <code>{String(fact)}</code>
                  </div>
                ))}
            </article>
          );
        })}
      </section>
      {pending && !terminal && (
        <section
          ref={approvalRef}
          className="approval-banner approval-attention"
        >
          <div>
            <span className="tag yellow-tag">
              Human approval {approvalNumber}
            </span>
            <h2>APPROVE REMEDIATION?</h2>
            <p>
              The LangGraph workflow is paused on approval {approvalNumber}.
              This card was brought into view automatically. Choose an action to
              resume this interrupt.
            </p>
          </div>
          <div className="approval-banner-actions">
            <Button dark onClick={() => onApprove("approve")}>
              <Check size={15} /> Approve
            </Button>
            <Button onClick={() => onApprove("more_evidence")}>
              <Search size={15} /> More evidence
            </Button>
            <Button className="reject" onClick={() => onApprove("reject")}>
              <X size={15} /> Reject
            </Button>
          </div>
        </section>
      )}
    </>
  );
}
