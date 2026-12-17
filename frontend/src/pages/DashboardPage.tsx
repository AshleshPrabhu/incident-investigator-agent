import { useEffect, useState } from "react";
import { Activity, AlertTriangle, Check, RefreshCcw, Zap } from "lucide-react";
import {
  incidentforgeApi,
  type HealthResponse,
  type ScenarioPayload,
} from "../api";
import { Button, PageHeader, Stat } from "../components/AppShell";

export function DashboardPage({
  scenario,
  onRun,
}: {
  scenario: ScenarioPayload;
  onRun: () => void;
}) {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState("");
  const refresh = () =>
    incidentforgeApi
      .health()
      .then(setHealth)
      .catch((e) => setError(e.message));
  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 15000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <>
      <PageHeader eyebrow="CONTROL ROOM · SANDBOX" title="IncidentForge">
        <Button onClick={refresh}>
          <RefreshCcw size={15} /> Refresh API
        </Button>
        <Button dark onClick={onRun}>
          <Zap size={15} /> Run investigation
        </Button>
      </PageHeader>
      {error && (
        <div className="limit-banner">
          <AlertTriangle size={18} />
          <div>
            <b>Control plane unavailable</b>
            <p>{error}. Start FastAPI on port 9100.</p>
          </div>
        </div>
      )}
      <div className="dashboard-grid">
        <section className="hero-card">
          <span className="severity">
            <span /> SANDBOX READY
          </span>
          <h2>
            CONFIGURE.
            <br />
            INJECT. VERIFY.
          </h2>
          <p>
            IncidentForge runs your real LangGraph investigator against an
            isolated failure scenario and streams the evidence back here.
          </p>
          <div className="stat-row">
            <Stat
              label="FAILURE"
              value={scenario.failure_type.replace("_", " ")}
            />
            <Stat label="TARGET" value={scenario.target_service} />
            <Stat label="HITL" value="ENABLED" />
            <Stat label="MODE" value="SANDBOX" />
          </div>
        </section>
        <section className="approval-card">
          <div className="approval-title">
            <span className="robot-icon">
              <Activity size={19} />
            </span>
            <div>
              <span className="eyebrow">FASTAPI CONTROL PLANE</span>
              <h3>
                {health?.provider_status === "configured"
                  ? "GROQ CONNECTED"
                  : "WAITING FOR GROQ KEY"}
              </h3>
            </div>
          </div>
          <div className="provider-line">
            <span>Provider</span>
            <b>{health?.provider ?? "—"}</b>
          </div>
          <div className="provider-line">
            <span>Model</span>
            <b>{health?.model ?? "—"}</b>
          </div>
          <div className="provider-line">
            <span>Retries</span>
            <b>{health?.retry_count ?? 0}</b>
          </div>
          <p className="muted">
            This status is fetched from <code>/api/incidentforge/health</code>,
          </p>
        </section>
        <section className="service-row">
          {["api", "orders", "payments", "worker"].map((name, index) => (
            <div
              className={`service-card ${index === 2 ? "down" : index === 1 ? "degraded" : "healthy"}`}
              key={name}
            >
              <div className="service-top">
                <code>{name}</code>
                <span className="status-chip mint">Sandbox</span>
              </div>
              <strong>{index === 2 ? "READY" : "HEALTHY"}</strong>
              <small>runtime service</small>
            </div>
          ))}
        </section>
        <section className="panel trace-panel">
          <div className="panel-heading">
            <div>
              <h3>WHAT HAPPENS WHEN YOU RUN</h3>
              <p className="muted">
                Everything runs in an isolated sandbox. Nothing touches a real
                system.
              </p>
            </div>
            <Check size={18} />
          </div>
          <div className="how-steps">
            <div>
              <span>1</span>
              <b>Inject a failure</b>
              <p>
                Pick a scenario such as a memory leak, bad deploy or slow
                database.
              </p>
            </div>
            <div>
              <span>2</span>
              <b>Investigate</b>
              <p>
                Agents read metrics, logs and recent changes in parallel and
                rank the likely causes.
              </p>
            </div>
            <div>
              <span>3</span>
              <b>Approve the fix</b>
              <p>
                The agent proposes a restart or rollback. Nothing runs until you
                approve it.
              </p>
            </div>
            <div>
              <span>4</span>
              <b>Verify recovery</b>
              <p>
                Service health is re-checked and you get a final report with the
                evidence.
              </p>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
