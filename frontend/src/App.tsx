import { useEffect, useRef, useState } from "react";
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
const RUN_ID_KEY = "incidentforge_run_id";
const TERMINAL_STATUSES = [
  "completed",
  "stopped",
  "failed",
  "provider_limit",
];
export default function App() {
  const navigate = useNavigate();
  const terminalStream = useRef(false);
  const closeStream = useRef<(() => void) | null>(null);
  const closeTimer = useRef<number | null>(null);
  const [scenario, setScenario] = useState(initialScenario);
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState("ready");
  const [step, setStep] = useState(0);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [runState, setRunState] = useState<any>(null);
  const [showVideo, setShowVideo] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const stopStream = () => {
    if (closeTimer.current !== null) {
      window.clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
    closeStream.current?.();
    closeStream.current = null;
  };
  const attachStream = (activeRunId: string) => {
    stopStream();
    const close = subscribeToRun(
      activeRunId,
      (event) => {
        setEvents((old) => [...old.slice(-299), event]);
        if (event.step) setStep(Math.min(event.step, 12));
        const alreadyTerminal = terminalStream.current;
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
          !alreadyTerminal &&
          [
            "run_completed",
            "run_stopped",
            "provider_limit",
            "run_failed",
          ].includes(event.type)
        )
          incidentforgeApi
            .getRun(activeRunId)
            .then(setRunState)
            .catch((error) => setErrorMessage(error.message));
      },
      () => {
        if (terminalStream.current) {
          stopStream();
          return;
        }
        setErrorMessage(
          "Live event stream disconnected before a terminal event arrived. The backend may still be working; refresh the run status or restart the API server.",
        );
      },
      () => setEvents([]),
    );
    closeStream.current = close;
    closeTimer.current = window.setTimeout(stopStream, 15 * 60 * 1000);
  };
  useEffect(() => {
    const savedRunId = sessionStorage.getItem(RUN_ID_KEY);
    if (!savedRunId) return;
    let cancelled = false;
    incidentforgeApi
      .getRun(savedRunId)
      .then((run) => {
        if (cancelled) return;
        terminalStream.current = TERMINAL_STATUSES.includes(run.status);
        setRunId(run.run_id);
        setStatus(run.status);
        setStep(Math.min(run.step ?? 0, 12));
        setRunState(run);
        attachStream(run.run_id);
      })
      .catch((error: any) => {
        if (cancelled) return;
        if (error?.response?.status === 404) {
          sessionStorage.removeItem(RUN_ID_KEY);
        } else {
          setErrorMessage(
            error?.response?.data?.detail ??
              error?.message ??
              "Could not restore the investigation.",
          );
        }
      });
    return () => {
      cancelled = true;
      stopStream();
    };
  }, []);
  const start = async () => {
    setErrorMessage("");
    try {
      const run = await incidentforgeApi.createRun(scenario);
      sessionStorage.setItem(RUN_ID_KEY, run.run_id);
      terminalStream.current = false;
      setRunId(run.run_id);
      setStatus(run.status);
      setStep(1);
      setEvents([]);
      setRunState(null);
      navigate("/investigation");
      attachStream(run.run_id);
    } catch (error: any) {
      if (error?.response?.status === 409) {
        setErrorMessage(
          "The demo is busy, please try again in a few minutes.",
        );
        return;
      }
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
