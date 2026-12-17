import { useEffect, useState } from "react";
import { AlertTriangle, Code2, SlidersHorizontal, Zap } from "lucide-react";
import { incidentforgeApi, type ScenarioPayload } from "../api";
import { Button, PageHeader } from "../components/AppShell";

const failures = [
  ["crash", "Process exits"],
  ["timeout", "Calls never return"],
  ["memory_leak", "Slow heap growth"],
  ["bad_deploy", "Broken release"],
  ["db_slow", "Queries crawl"],
];
export function ScenarioPage({
  scenario,
  setScenario,
  onRun,
}: {
  scenario: ScenarioPayload;
  setScenario: (s: ScenarioPayload) => void;
  onRun: () => void;
}) {
  const [advanced, setAdvanced] = useState(false);
  const [preview, setPreview] = useState<any>(null);
  const [previewError, setPreviewError] = useState("");
  useEffect(() => {
    incidentforgeApi
      .previewScenario(scenario)
      .then(setPreview)
      .catch((e) => setPreviewError(e.message));
  }, [scenario]);
  const yaml = JSON.stringify(
    {
      scenario: {
        failure_type: scenario.failure_type,
        target_service: scenario.target_service,
        error_rate: scenario.error_rate,
        latency_ms: scenario.latency_ms,
        db_pool_size: scenario.db_pool_size,
        deployment: scenario.deployment,
        duration: scenario.duration,
      },
    },
    null,
    2,
  );
  return (
    <>
      <PageHeader
        eyebrow="SCENARIO BUILDER · SAFE CUSTOM CONFIG"
        title="Build an Incident"
      >
        <div className="toggle">
          <button
            className={!advanced ? "on" : ""}
            onClick={() => setAdvanced(false)}
          >
            <SlidersHorizontal size={14} /> Simple
          </button>
          <button
            className={advanced ? "on" : ""}
            onClick={() => setAdvanced(true)}
          >
            <Code2 size={14} /> JSON
          </button>
        </div>
        <Button dark onClick={onRun}>
          <Zap size={15} /> Inject & investigate
        </Button>
      </PageHeader>
      <div className="builder-layout">
        <section className="builder-main">
          <section className="builder-step">
            <h2>
              <span>1</span> PICK A FAILURE
            </h2>
            <div className="failure-grid">
              {failures.map(([value, help]) => (
                <button
                  className={`choice ${scenario.failure_type === value ? "selected" : ""}`}
                  key={value}
                  onClick={() =>
                    setScenario({ ...scenario, failure_type: value })
                  }
                >
                  <b>{value.replace("_", " ")}</b>
                  <small>{help}</small>
                </button>
              ))}
            </div>
          </section>
          <section className="builder-step">
            <h2>
              <span>2</span> TARGET SERVICE
            </h2>
            <div className="service-choice-grid">
              {["payments", "orders", "api", "worker"].map((service) => (
                <button
                  className={`choice ${scenario.target_service === service ? "selected" : ""}`}
                  key={service}
                  onClick={() =>
                    setScenario({ ...scenario, target_service: service })
                  }
                >
                  <code>{service}</code>
                  <small>isolated sandbox target</small>
                </button>
              ))}
            </div>
          </section>
          {advanced ? (
            <section className="editor-card">
              <div className="editor-top">
                <span>scenario.json</span>
                <span className="valid">Validated by API</span>
              </div>
              <textarea value={yaml} readOnly spellCheck={false} />
            </section>
          ) : (
            <section className="builder-step">
              <h2>
                <span>3</span> DIAL IT IN
              </h2>
              <div className="dial-grid">
                <div className="field-card">
                  <div>
                    <b>Error rate</b>
                    <strong>{Math.round(scenario.error_rate * 100)}%</strong>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max="100"
                    value={scenario.error_rate * 100}
                    onChange={(e) =>
                      setScenario({
                        ...scenario,
                        error_rate: Number(e.target.value) / 100,
                      })
                    }
                  />
                </div>
                <div className="field-card">
                  <div>
                    <b>Latency / DB slow</b>
                    <strong>{scenario.latency_ms} ms</strong>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max="30000"
                    value={scenario.latency_ms}
                    onChange={(e) =>
                      setScenario({
                        ...scenario,
                        latency_ms: Number(e.target.value),
                      })
                    }
                  />
                </div>
                <div className="field-card">
                  <div>
                    <b>DB pool max</b>
                    <strong>{scenario.db_pool_size}</strong>
                  </div>
                  <input
                    type="range"
                    min="1"
                    max="50"
                    value={scenario.db_pool_size}
                    onChange={(e) =>
                      setScenario({
                        ...scenario,
                        db_pool_size: Number(e.target.value),
                      })
                    }
                  />
                </div>
                <div className="field-card">
                  <div>
                    <b>Observation duration</b>
                  </div>
                  <select
                    className="text-input"
                    value={scenario.duration}
                    onChange={(e) =>
                      setScenario({ ...scenario, duration: e.target.value })
                    }
                  >
                    <option>5 min</option>
                    <option>10 min</option>
                    <option>20 min</option>
                    <option>30 min</option>
                  </select>
                </div>
                <div className="field-card">
                  <div>
                    <b>Deployment label</b>
                  </div>
                  <input
                    className="text-input"
                    value={scenario.deployment}
                    onChange={(e) =>
                      setScenario({ ...scenario, deployment: e.target.value })
                    }
                    placeholder="v2.14.2"
                  />
                </div>
              </div>
            </section>
          )}
        </section>
        <aside className="preview-column">
          <section className="preview-card">
            <div className="panel-heading">
              <h2>LIVE PREVIEW</h2>
              <span className="tag blue-tag">Axios POST</span>
            </div>
            {previewError ? (
              <p>{previewError}</p>
            ) : (
              <>
                {Object.entries(preview?.projected ?? {}).map(
                  ([key, value]) => (
                    <div className="meter" key={key}>
                      <div>
                        <b>{key.replaceAll("_", " ")}</b>
                        <strong>{String(value)}</strong>
                      </div>
                      <i className="red" />
                    </div>
                  ),
                )}
                <div className="heads-up">
                  <AlertTriangle size={15} />
                  <div>
                    <b>Sandbox only</b>
                    <p>{preview?.warning ?? "Previewing configuration..."}</p>
                  </div>
                </div>
              </>
            )}
          </section>
        </aside>
      </div>
    </>
  );
}
