import axios from "axios";

export type ScenarioPayload = {
  scenario_id?: string;
  failure_type: string;
  target_service: string;
  error_rate: number;
  latency_ms: number;
  db_pool_size: number;
  deployment: string;
  duration: string;
};

export type IncidentEvent = {
  type: string;
  ts: string;
  step?: number;
  payload?: Record<string, any>;
};

export type RunResponse = { run_id: string; status: string; mode?: string };
export type RunState = {
  run_id: string;
  status: string;
  scenario: ScenarioPayload;
  step: number;
  state: Record<string, any>;
};
export type HealthResponse = {
  mode: string;
  provider: string;
  model: string;
  provider_status: string;
  requests_used?: number | null;
  tokens_used?: number | null;
  retry_count?: number;
  backoff_seconds?: number;
  stopped_by_rate_limit?: boolean;
  remaining_budget?: number | null;
};

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/incidentforge";

export const apiClient = axios.create({
  baseURL: API_BASE,
  headers: { "Content-Type": "application/json" },
  timeout: 30_000,
});

apiClient.interceptors.request.use((config) => {
  console.info(
    `[IncidentForge API] ${String(config.method).toUpperCase()} ${config.baseURL}${config.url}`,
  );
  return config;
});
apiClient.interceptors.response.use(
  (response) => {
    console.info(
      `[IncidentForge API] ${response.status} ${response.config.url}`,
    );
    return response;
  },
  (error) => {
    console.error(
      "[IncidentForge API] request failed",
      error.response?.status,
      error.response?.data ?? error.message,
    );
    return Promise.reject(error);
  },
);

export const incidentforgeApi = {
  health: () => apiClient.get<HealthResponse>("/health").then((r) => r.data),
  previewScenario: (scenario: ScenarioPayload) =>
    apiClient.post("/scenarios/preview", scenario).then((r) => r.data),
  createRun: (scenario: ScenarioPayload) =>
    apiClient.post<RunResponse>("/runs", scenario).then((r) => r.data),
  getRun: (runId: string) =>
    apiClient.get<RunState>(`/runs/${runId}`).then((r) => r.data),
  approval: (runId: string, decision: "approve" | "reject" | "more_evidence") =>
    apiClient.post(`/runs/${runId}/approval`, { decision }).then((r) => r.data),
  control: (runId: string, action: "pause" | "resume" | "stop") =>
    apiClient.post(`/runs/${runId}/control`, { action }).then((r) => r.data),
  benchmarks: () => apiClient.get("/benchmarks").then((r) => r.data),
  eventsUrl: (runId: string) => `${API_BASE}/runs/${runId}/events`,
};

export function subscribeToRun(
  runId: string,
  onEvent: (event: IncidentEvent) => void,
  onError?: (error: Event) => void,
  onOpen?: () => void,
) {
  const stream = new EventSource(incidentforgeApi.eventsUrl(runId));
  stream.onopen = () => {
    console.info(`[IncidentForge API] SSE connected /runs/${runId}/events`);
    onOpen?.();
  };
  stream.onmessage = (message) => {
    try {
      onEvent(JSON.parse(message.data) as IncidentEvent);
    } catch (error) {
      console.warn("[IncidentForge API] malformed SSE event", error);
    }
  };
  stream.onerror = (event) => {
    console.error("[IncidentForge API] SSE disconnected", event);
    onError?.(event);
  };
  return () => stream.close();
}
