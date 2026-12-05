import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { IncidentJourneyPanel } from "../components/IncidentJourneyPanel";
import {
  activateFault,
  fetchDemoShopHealth,
  fetchLiveTelemetry,
  fetchProducts,
  resetAllFaults,
  submitCheckout,
} from "../services/demoShopApi";
import { fetchIncidentInvestigations, triggerIncidentInvestigation } from "../services/investigationApi";
import { fetchIncidentDetail, fetchIncidents } from "../services/monitoringApi";
import {
  approveRecoveryPlan,
  executeRecoveryPlan,
  fetchIncidentRecoveryPlans,
  fetchRecoveryStatus,
  generateRecoveryPlan,
  setRecoveryAutonomousMode,
} from "../services/recoveryApi";
import { fetchIncidentVerification } from "../services/recoveryVerificationApi";
import type { DemoShopStatusSnapshot, LiveTelemetryResponse } from "../types/demoShop";
import type { Investigation } from "../types/investigation";
import type { IncidentDetail } from "../types/monitoring";
import type { RecoveryPlan } from "../types/recovery";
import type { IncidentVerificationDetail } from "../types/recoveryVerification";

type ScenarioKey = "F001" | "F002" | "F003";

interface ScenarioSpec {
  key: ScenarioKey;
  title: string;
  description: string;
  config: Record<string, number>;
  expectedRules: string[];
  expectedService: string;
}

const SCENARIOS: Record<ScenarioKey, ScenarioSpec> = {
  F001: {
    key: "F001",
    title: "Scenario A — Database Latency Degradation (F001)",
    description:
      "Injects controlled PostgreSQL pg_sleep latency (2.2s), drives real catalog/checkout traffic, triggers D004/D006, investigates, remediates via DEACTIVATE_FAULT, and verifies recovery.",
    config: { latency_seconds: 2.2 },
    expectedRules: ["D004", "D006"],
    expectedService: "demo-shop",
  },
  F002: {
    key: "F002",
    title: "Scenario B — Product API Degradation (F002)",
    description:
      "Injects controlled Product API latency (1.8s), streams /api/v1/products traffic, detects D003/D006 on product-api, analyzes symptoms, remediates, and verifies latency drop.",
    config: { latency_seconds: 1.8 },
    expectedRules: ["D003", "D006"],
    expectedService: "product-api",
  },
  F003: {
    key: "F003",
    title: "Scenario C — Payment API Degradation (F003)",
    description:
      "Injects controlled Payment API latency (1.8s), executes real transactional checkouts, detects D003/D006 on payment-api, investigates, remediates, and verifies recovery.",
    config: { latency_seconds: 1.8 },
    expectedRules: ["D003", "D006"],
    expectedService: "payment-api",
  },
};

export function DemoModePage() {
  const [scenario, setScenario] = useState<ScenarioKey>("F001");
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [statusLog, setStatusLog] = useState<string[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [startedAtIso, setStartedAtIso] = useState<string | null>(null);

  const [shopHealth, setShopHealth] = useState<DemoShopStatusSnapshot | null>(null);
  const [telemetry, setTelemetry] = useState<LiveTelemetryResponse | null>(null);
  const [incident, setIncident] = useState<IncidentDetail | null>(null);
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [plan, setPlan] = useState<RecoveryPlan | null>(null);
  const [verification, setVerification] = useState<IncidentVerificationDetail | null>(null);
  const [autonomousEnabled, setAutonomousEnabled] = useState<boolean>(false);

  const [operatorToken, setOperatorToken] = useState<string>("");
  const [isBusyAction, setIsBusyAction] = useState<boolean>(false);

  const abortRef = useRef<AbortController | null>(null);

  const appendLog = useCallback((line: string) => {
    const stamp = new Date().toLocaleTimeString();
    setStatusLog((prev) => [`[${stamp}] ${line}`, ...prev].slice(0, 40));
  }, []);

  const refreshLiveSnapshot = useCallback(async () => {
    try {
      const [healthRes, telRes, recStatus] = await Promise.allSettled([
        fetchDemoShopHealth(),
        fetchLiveTelemetry(60),
        fetchRecoveryStatus(),
      ]);
      if (healthRes.status === "fulfilled" && healthRes.value?.overallStatus) {
        setShopHealth(healthRes.value);
      }
      if (
        telRes.status === "fulfilled" &&
        telRes.value &&
        typeof telRes.value.throughput_rps === "number"
      ) {
        setTelemetry(telRes.value);
      }
      if (recStatus.status === "fulfilled" && recStatus.value) {
        setAutonomousEnabled(Boolean(recStatus.value.autonomous_mode_enabled));
      }
    } catch {
      // Ignore transient poll errors
    }
  }, []);

  useEffect(() => {
    void refreshLiveSnapshot();
    const id = window.setInterval(() => void refreshLiveSnapshot(), 3000);
    return () => window.clearInterval(id);
  }, [refreshLiveSnapshot]);

  // Poll incident, investigation, plan, verification once demo started
  useEffect(() => {
    if (!startedAtIso) return;
    const spec = SCENARIOS[scenario];
    const startedMs = Date.parse(startedAtIso) - 5000;

    const poll = async () => {
      try {
        let currentIncident = incident;
        if (!currentIncident) {
          const list = await fetchIncidents({ limit: 15, offset: 0 });
          const matched =
            list.items.find(
              (item) =>
                Date.parse(item.started_at) >= startedMs &&
                item.status !== "RESOLVED" &&
                (spec.expectedRules.includes(item.rule_id) ||
                  item.affected_service === spec.expectedService),
            ) ??
            list.items.find(
              (item) => Date.parse(item.started_at) >= startedMs && item.status !== "RESOLVED",
            );
          if (matched) {
            setIncident(matched);
            currentIncident = matched;
            appendLog(
              `Incident #${matched.id} detected (${matched.rule_id} on ${matched.affected_service}).`,
            );
          }
        } else {
          const fresh = await fetchIncidentDetail(currentIncident.id);
          setIncident(fresh);
          if (fresh.status === "RESOLVED" && isRunning) {
            appendLog(`Incident #${fresh.id} RESOLVED cleanly.`);
            setIsRunning(false);
          }
        }

        if (currentIncident) {
          const [invs, plans, ver] = await Promise.all([
            fetchIncidentInvestigations(currentIncident.id),
            fetchIncidentRecoveryPlans(currentIncident.id),
            fetchIncidentVerification(currentIncident.id),
          ]);
          const latestInv = invs[0] ?? null;
          setInvestigation(latestInv);
          setPlan(plans[0] ?? null);
          setVerification(ver);
        }
      } catch {
        // Ignore transient poll failures
      }
    };

    void poll();
    const id = window.setInterval(() => void poll(), 2500);
    return () => window.clearInterval(id);
  }, [startedAtIso, incident, scenario, isRunning, appendLog]);

  const handleStartDemo = async () => {
    if (abortRef.current) {
      abortRef.current.abort();
    }
    const controller = new AbortController();
    abortRef.current = controller;

    setErrorMsg(null);
    setIncident(null);
    setInvestigation(null);
    setPlan(null);
    setVerification(null);
    setStatusLog([]);
    setIsRunning(true);
    const nowIso = new Date().toISOString();
    setStartedAtIso(nowIso);

    const spec = SCENARIOS[scenario];
    try {
      appendLog("Resetting active Demo Shop faults...");
      await resetAllFaults();

      appendLog(`Injecting ${spec.key} with config ${JSON.stringify(spec.config)}...`);
      await activateFault(spec.key, spec.config, 300);

      appendLog("Driving real Demo Shop traffic (catalog & checkout) so metrics & detection fire...");
      const productsResp = await fetchProducts();
      const firstProductId = productsResp.items[0]?.id ?? 1;

      for (let i = 0; i < 12; i += 1) {
        if (controller.signal.aborted) break;
        try {
          if (scenario === "F003") {
            await Promise.allSettled([
              submitCheckout([{ product_id: firstProductId, quantity: 1 }], "test_card_ok"),
              fetchProducts(),
            ]);
          } else {
            await Promise.allSettled([
              fetchProducts(),
              submitCheckout([{ product_id: firstProductId, quantity: 1 }], "test_card_ok"),
            ]);
          }
        } catch {
          // Expected under injected errors/timeouts
        }
        await new Promise((r) => window.setTimeout(r, 900));
      }
      if (!controller.signal.aborted) {
        appendLog("Traffic burst finished; waiting for detection, AI investigation, and remediation.");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to start demo.");
      setIsRunning(false);
    }
  };

  const handleStopAndReset = async () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    setIsBusyAction(true);
    setErrorMsg(null);
    try {
      await resetAllFaults();
      appendLog("Environment reset: all active faults deactivated.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reset failed.");
    } finally {
      setIsRunning(false);
      setIsBusyAction(false);
      void refreshLiveSnapshot();
    }
  };

  const handleApproveAndExecute = async () => {
    if (!incident) return;
    if (!operatorToken.trim()) {
      setErrorMsg("Enter X-Operator-Token before approving remediation.");
      return;
    }
    setIsBusyAction(true);
    setErrorMsg(null);
    try {
      let currentInv = investigation;
      if (!currentInv || currentInv.status !== "COMPLETED") {
        appendLog("Triggering manual AI investigation...");
        currentInv = await triggerIncidentInvestigation(incident.id);
        setInvestigation(currentInv);
        for (let i = 0; i < 15; i += 1) {
          await new Promise((r) => window.setTimeout(r, 1000));
          const list = await fetchIncidentInvestigations(incident.id);
          if (list[0]?.status === "COMPLETED") {
            currentInv = list[0];
            setInvestigation(currentInv);
            break;
          }
        }
      }

      let currentPlan = plan;
      if (!currentPlan) {
        appendLog("Generating policy-checked recovery plan...");
        currentPlan = await generateRecoveryPlan(incident.id);
        setPlan(currentPlan);
      }

      if (currentPlan.status !== "VALIDATED") {
        setErrorMsg(`Plan #${currentPlan.id} is ${currentPlan.status}: ${currentPlan.reason}`);
        return;
      }

      if (currentPlan.approval?.status === "PENDING") {
        appendLog(`Approving plan #${currentPlan.id} (${currentPlan.action})...`);
        currentPlan = await approveRecoveryPlan({
          planId: currentPlan.id,
          actor: "demo-operator",
          reason: "Demo walkthrough operator approval",
          operatorToken: operatorToken.trim(),
        });
        setPlan(currentPlan);
      }

      if (!currentPlan.execution) {
        appendLog(`Executing ${currentPlan.action} on ${currentPlan.target}...`);
        await executeRecoveryPlan({
          planId: currentPlan.id,
          actor: "demo-operator",
          operatorToken: operatorToken.trim(),
        });
      }
      appendLog("Remediation queued; post-recovery verification loop is running...");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Remediation step failed.");
    } finally {
      setIsBusyAction(false);
    }
  };

  const handleToggleAutonomousMode = async () => {
    if (!operatorToken.trim()) {
      setErrorMsg("Enter X-Operator-Token to toggle Mode 2 Autonomous Remediation.");
      return;
    }
    setIsBusyAction(true);
    setErrorMsg(null);
    try {
      const nextVal = !autonomousEnabled;
      const res = await setRecoveryAutonomousMode({
        autonomousEnabled: nextVal,
        actor: "demo-operator",
        operatorToken: operatorToken.trim(),
      });
      setAutonomousEnabled(res.autonomous_mode_enabled);
      appendLog(
        `Recovery Mode set to ${
          res.autonomous_mode_enabled ? "Mode 2 (Autonomous LOW-risk)" : "Mode 1 (Human Approval)"
        }.`,
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to toggle autonomous mode.");
    } finally {
      setIsBusyAction(false);
    }
  };

  const spec = SCENARIOS[scenario];

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <h2 className="section-title">Run Full Demo — Autonomous Operations Showcase</h2>
          <p className="page-subtitle">
            End-to-end live flow: fault injection, real traffic, Prometheus detection, RCA, controlled remediation, and verification.
          </p>
        </div>
        <div className="controls-bar">
          <span
            className={`status-badge ${
              shopHealth?.overallStatus === "ok"
                ? "status-healthy"
                : shopHealth?.overallStatus === "degraded"
                  ? "status-loading"
                  : "status-unavailable"
            }`}
          >
            Demo Shop: {(shopHealth?.overallStatus ?? "unknown").toUpperCase()}
          </span>
          <button
            type="button"
            className="danger-button"
            onClick={() => void handleStopAndReset()}
            disabled={isBusyAction}
          >
            Stop &amp; Reset Environment
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Demo Console Alert</strong>
            <span>{errorMsg}</span>
          </div>
        </div>
      )}

      <section className="status-card" aria-label="Scenario Selection">
        <div className="status-card-top">
          <h3 className="fault-card-title">1. Choose Real Scenario &amp; Governance Mode</h3>
          <span className="meta-pill">
            Mode:{" "}
            <strong>
              {autonomousEnabled
                ? "Mode 2: Controlled Autonomous (LOW-risk DEACTIVATE_FAULT)"
                : "Mode 1: Human-in-the-Loop Approval"}
            </strong>
          </span>
        </div>

        <div className="scenario-tabs">
          {(Object.keys(SCENARIOS) as ScenarioKey[]).map((key) => (
            <button
              key={key}
              type="button"
              className={`secondary-button ${scenario === key ? "nav-link-active" : ""}`}
              onClick={() => setScenario(key)}
              disabled={isRunning}
            >
              {SCENARIOS[key].title}
            </button>
          ))}
        </div>

        <p className="status-card-detail" style={{ color: "var(--text-primary)" }}>
          {spec.description}
        </p>

        <div className="controls-bar">
          <button
            type="button"
            className="refresh-button"
            onClick={() => void handleStartDemo()}
            disabled={isRunning || isBusyAction}
          >
            {isRunning ? "Running Scenario..." : `Launch ${spec.key} Full Demo`}
          </button>

          <label className="control-label">
            Operator Token
            <input
              type="password"
              className="control-input"
              placeholder="X-Operator-Token"
              value={operatorToken}
              onChange={(e) => setOperatorToken(e.target.value)}
            />
          </label>

          <button
            type="button"
            className="secondary-button"
            onClick={() => void handleToggleAutonomousMode()}
            disabled={isBusyAction}
          >
            {autonomousEnabled ? "Switch to Mode 1 (Manual Approval)" : "Enable Mode 2 (Auto LOW-risk)"}
          </button>
        </div>
      </section>

      {telemetry && typeof telemetry.throughput_rps === "number" && (
        <section className="cards-grid" aria-label="Live Telemetry Snapshot">
          <div className="status-card">
            <h4 className="fault-card-title">Throughput / 5xx Rate</h4>
            <div className="status-card-value">
              {telemetry.throughput_rps.toFixed(2)} req/s
            </div>
            <div className="status-card-detail">
              5xx Rate: {(telemetry.error_5xx_rate * 100).toFixed(1)}% · Requests (60s):{" "}
              {telemetry.total_requests}
            </div>
          </div>
          <div className="status-card">
            <h4 className="fault-card-title">Latency p95 / p99</h4>
            <div className="status-card-value">
              {telemetry.p95_latency_ms.toFixed(0)} ms
            </div>
            <div className="status-card-detail">
              p99: {telemetry.p99_latency_ms.toFixed(0)} ms · DB avg:{" "}
              {telemetry.db_avg_latency_ms.toFixed(1)} ms
            </div>
          </div>
          <div className="status-card">
            <h4 className="fault-card-title">DB Pool &amp; Host Resources</h4>
            <div className="status-card-value">
              {telemetry.db_pool.checked_out ?? "—"}/{telemetry.db_pool.size ?? "—"} conns
            </div>
            <div className="status-card-detail">
              CPU:{" "}
              {telemetry.host.cpu_percent !== null
                ? `${telemetry.host.cpu_percent.toFixed(1)}%`
                : "unavailable"}{" "}
              · Mem:{" "}
              {telemetry.host.memory_percent !== null
                ? `${telemetry.host.memory_percent.toFixed(1)}%`
                : "unavailable"}
            </div>
          </div>
        </section>
      )}

      {incident && (
        <>
          <IncidentJourneyPanel
            incidentId={incident.id}
            incidentStatus={incident.status}
            refreshMs={2500}
          />

          <section className="status-card" aria-label="Demo Operator Controls">
            <div className="status-card-top">
              <div>
                <h3 className="fault-card-title">
                  Active Incident #{incident.id}: {incident.title}
                </h3>
                <div className="fault-meta-line">
                  Status: <strong>{incident.status}</strong> · Rule:{" "}
                  <code>{incident.rule_id}</code> · Investigation:{" "}
                  <code>{investigation?.status ?? "WAITING"}</code> (
                  {investigation?.provider ?? "—"}) · Plan:{" "}
                  <code>{plan ? `${plan.action} (${plan.risk})` : "PENDING"}</code> · Verification:{" "}
                  <code>{verification?.outcome_label ?? verification?.execution_verification_status ?? "—"}</code>
                </div>
              </div>
              <Link to={`/incidents/${incident.id}`} className="table-link">
                Open Full Incident View →
              </Link>
            </div>

            {investigation?.report && (
              <div className="ai-subcard">
                <strong>AI / Fallback Analysis ({investigation.provider}):</strong>
                <span>{String((investigation.report as { summary?: string }).summary ?? "")}</span>
              </div>
            )}

            {incident.status !== "RESOLVED" && (
              <div className="controls-bar">
                <button
                  type="button"
                  className="refresh-button"
                  onClick={() => void handleApproveAndExecute()}
                  disabled={isBusyAction}
                >
                  {isBusyAction ? "Processing..." : "Approve & Execute Controlled Remediation"}
                </button>
              </div>
            )}

            {verification?.before_after_metrics &&
              verification.before_after_metrics.length > 0 && (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Metric</th>
                        <th>Before</th>
                        <th>After</th>
                        <th>Delta</th>
                      </tr>
                    </thead>
                    <tbody>
                      {verification.before_after_metrics.map((row) => (
                        <tr key={`${row.metric_name}-${row.service ?? "all"}`}>
                          <td>
                            <code>{row.metric_name}</code>{" "}
                            {row.service ? `(${row.service})` : ""}
                          </td>
                          <td>{row.before_value ?? "—"}</td>
                          <td>{row.after_value ?? "—"}</td>
                          <td>
                            {row.delta !== null
                              ? `${row.delta > 0 ? "+" : ""}${row.delta}`
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
          </section>
        </>
      )}

      {statusLog.length > 0 && (
        <section className="status-card" aria-label="Live Demo Execution Log">
          <h3 className="fault-card-title">Live Demo Event Log</h3>
          <div className="monitor-panel">
            {statusLog.map((line, idx) => (
              <div key={`${idx}-${line.slice(0, 16)}`} className="fault-meta-line">
                <code>{line}</code>
              </div>
            ))}
          </div>
        </section>
      )}
    </main>
  );
}
