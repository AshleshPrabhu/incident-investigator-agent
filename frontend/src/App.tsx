import { useRef, useState } from "react";
import { Route, Routes, useNavigate } from "react-router-dom";
import { Play, X } from "lucide-react";
import { AppShell, Button } from "./components/AppShell";
import {
  incidentforgeApi,
  subscribeToRun,
  type IncidentEvent,
  type ScenarioPayload,
} from "./api";
import { DashboardPage } from "./pages/DashboardPage";
import { ScenarioPage } from "./pages/ScenarioPage";
import { InvestigationPage } from "./pages/InvestigationPage";
import { BenchmarksPage, ResultsPage } from "./pages/ResultsPages";
import { WorkflowPage } from "./pages/WorkflowPage";

const initialScenario: ScenarioPayload = {
  failure_type: "crash",
  target_service: "payments",
  error_rate: 0.62,
  latency_ms: 3000,
  db_pool_size: 5,
  deployment: "v2.14.2",
  duration: "10 min",
};
export default function App() {
  const navigate = useNavigate();
  const terminalStream = useRef(false);
  const [scenario, setScenario] = useState(initialScenario);
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState("ready");
  const [step, setStep] = useState(0);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [runState, setRunState] = useState<any>(null);
  const [showVideo, setShowVideo] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const start = async () => {
    setStatus("starting");
    terminalStream.current = false;
    setErrorMessage("");
    setStep(1);
    setEvents([]);
    setRunState(null);
    navigate("/investigation");
    try {
      const run = await incidentforgeApi.createRun(scenario);
      setRunId(run.run_id);
      setStatus(run.status);
      const close = subscribeToRun(
        run.run_id,
        (event) => {
          setEvents((old) => [...old.slice(-299), event]);
          if (event.step) setStep(Math.min(event.step, 12));
          if (event.type === "run_completed") {
            terminalStream.current = true;
            setStatus("completed");
          } else if (event.type === "run_stopped") {
            terminalStream.current = true;
            setStatus("stopped");
          } else if (event.type === "provider_limit") {
            terminalStream.current = true;
            setStatus("provider_limit");
            setErrorMessage(
              String(event.payload?.message ?? "Groq provider limit reached."),
            );
          } else if (event.type === "run_failed") {
            terminalStream.current = true;
            setStatus("failed");
            setErrorMessage(
              String(event.payload?.message ?? "The investigation failed."),
            );
          } else if (event.type === "approval_required")
            setStatus("awaiting_approval");
          else if (!["approval_recorded"].includes(event.type))
            setStatus(event.type);
          if (
            [
              "run_completed",
              "run_stopped",
              "provider_limit",
              "run_failed",
            ].includes(event.type)
          )
            incidentforgeApi
              .getRun(run.run_id)
              .then(setRunState)
              .catch((error) => setErrorMessage(error.message));
        },
        () => {
          if (!terminalStream.current)
            setErrorMessage(
              "Live event stream disconnected before a terminal event arrived. The backend may still be working; refresh the run status or restart the API server.",
            );
        },
      );
      window.setTimeout(close, 15 * 60 * 1000);
    } catch (error: any) {
      setStatus("failed");
      setErrorMessage(
        error?.response?.data?.detail ??
          error?.message ??
          "Could not start the investigation.",
      );
    }
  };
  const approve = (decision: "approve" | "reject" | "more_evidence") => {
    if (runId)
      incidentforgeApi
        .approval(runId, decision)
        .catch((error: any) =>
          setErrorMessage(error?.response?.data?.detail ?? error.message),
        );
  };
  const control = (action: "pause" | "resume" | "stop") => {
    if (runId)
      incidentforgeApi
        .control(runId, action)
        .then((r) => setStatus(r.status))
        .catch((error: any) =>
          setErrorMessage(error?.response?.data?.detail ?? error.message),
        );
  };
  return (
    <AppShell onVideo={() => setShowVideo(true)}>
      {errorMessage && (
        <div className="global-error" role="alert">
          <b>
            {status === "provider_limit"
              ? "Groq limit reached"
              : "Investigation issue"}
          </b>
          <span>{errorMessage}</span>
          <button onClick={() => setErrorMessage("")}>Dismiss</button>
        </div>
      )}
      <Routes>
        <Route
          path="/"
          element={<DashboardPage scenario={scenario} onRun={start} />}
        />
        <Route
          path="/scenario"
          element={
            <ScenarioPage
              scenario={scenario}
              setScenario={setScenario}
              onRun={start}
            />
          }
        />
        <Route
          path="/investigation"
          element={
            <InvestigationPage
              runId={runId}
              status={status}
              step={step}
              events={events}
              onApprove={approve}
              onControl={control}
            />
          }
        />
        <Route
          path="/results"
          element={
            <ResultsPage runId={runId} state={runState} onRerun={start} />
          }
        />
        <Route path="/benchmarks" element={<BenchmarksPage />} />
        <Route path="/workflow" element={<WorkflowPage />} />
      </Routes>
      {showVideo && (
        <div className="modal-backdrop" onClick={() => setShowVideo(false)}>
          <div className="video-modal" onClick={(e) => e.stopPropagation()}>
            <button className="close-modal" onClick={() => setShowVideo(false)}>
              <X size={18} />
            </button>
            <iframe
              src="https://www.youtube-nocookie.com/embed/7ojCtX-uRz0?rel=0"
              title="IncidentForge demo video"
              style={{ width: "100%", aspectRatio: "16 / 9", border: 0 }}
              allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
              referrerPolicy="strict-origin-when-cross-origin"
              allowFullScreen
            />
            <h2>IncidentForge in action</h2>
            <p>
              Scenario injection, streamed agent trace, HITL approval, and
              recovery validation.
            </p>
            <Button dark onClick={() => setShowVideo(false)}>
              Close
            </Button>
          </div>
        </div>
      )}
    </AppShell>
  );
}
