import { useCallback, useEffect, useRef, useState } from "react";
import {
  activateFault,
  deactivateFault,
  fetchActiveFaults,
  fetchFaults,
  fetchLiveTelemetry,
  resetAllFaults,
} from "../services/demoShopApi";
import type {
  FaultAuditEntry,
  FaultState,
  LiveTelemetryResponse,
} from "../types/demoShop";

interface PendingConfirmation {
  fault: FaultState;
  config: Record<string, number>;
  durationSeconds: number;
}

function formatRemainingSeconds(expiresAt: string | null, serverOffsetMs: number): number | null {
  if (!expiresAt) {
    return null;
  }
  const expiresMs = Date.parse(expiresAt);
  if (Number.isNaN(expiresMs)) {
    return null;
  }
  const serverNow = Date.now() + serverOffsetMs;
  return Math.max(0, Math.ceil((expiresMs - serverNow) / 1000));
}

export function FailureLabPage() {
  const [faults, setFaults] = useState<FaultState[]>([]);
  const [auditHistory, setAuditHistory] = useState<FaultAuditEntry[]>([]);
  const [faultInjectionEnabled, setFaultInjectionEnabled] = useState<boolean>(true);
  const [environment, setEnvironment] = useState<string>("unknown");
  const [maxDuration, setMaxDuration] = useState<number>(600);
  const [defaultDuration, setDefaultDuration] = useState<number>(300);
  const [serverOffsetMs, setServerOffsetMs] = useState<number>(0);

  const [paramDrafts, setParamDrafts] = useState<Record<string, Record<string, number>>>({});
  const [durationDrafts, setDurationDrafts] = useState<Record<string, number>>({});
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmation | null>(null);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isMutating, setIsMutating] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [liveTelemetry, setLiveTelemetry] = useState<LiveTelemetryResponse | null>(null);
  const [, setTick] = useState<number>(0);
  const needsFullReloadRef = useRef<boolean>(false);

  const loadAllFaults = useCallback(async () => {
    try {
      const data = await fetchFaults();
      setFaults(data.faults);
      setAuditHistory(data.audit_history);
      setFaultInjectionEnabled(data.fault_injection_enabled);
      setEnvironment(data.environment);
      setMaxDuration(data.max_duration_seconds);
      setDefaultDuration(data.default_duration_seconds);

      const parsedServer = Date.parse(data.server_time);
      if (!Number.isNaN(parsedServer)) {
        setServerOffsetMs(parsedServer - Date.now());
      }

      setParamDrafts((prev) => {
        const next = { ...prev };
        for (const f of data.faults) {
          if (!next[f.id]) {
            next[f.id] = { ...f.default_config };
          }
        }
        return next;
      });
      setDurationDrafts((prev) => {
        const next = { ...prev };
        for (const f of data.faults) {
          if (next[f.id] === undefined) {
            next[f.id] = data.default_duration_seconds;
          }
        }
        return next;
      });
      setErrorMessage(null);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to load Failure Lab state.",
      );
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    needsFullReloadRef.current = faults.length === 0 || errorMessage !== null;
  }, [faults.length, errorMessage]);

  useEffect(() => {
    void loadAllFaults();
  }, [loadAllFaults]);

  // Poll active faults every 3 seconds; if initial catalog failed, reload full registry on recovery.
  useEffect(() => {
    const pollId = window.setInterval(async () => {
      if (needsFullReloadRef.current) {
        await loadAllFaults();
        return;
      }
      try {
        const [activeData, telRes] = await Promise.all([
          fetchActiveFaults(),
          fetchLiveTelemetry(60).catch(() => null),
        ]);
        if (telRes && typeof telRes.p95_latency_ms === "number") {
          setLiveTelemetry(telRes);
        }
        const parsedServer = Date.parse(activeData.server_time);
        if (!Number.isNaN(parsedServer)) {
          setServerOffsetMs(parsedServer - Date.now());
        }
        setFaultInjectionEnabled(activeData.fault_injection_enabled);
        const activeMap = new Map(
          activeData.active_faults.map((item) => [item.id, item]),
        );
        setFaults((prev) =>
          prev.map((fault) => {
            const activeMatch = activeMap.get(fault.id);
            if (activeMatch) {
              return activeMatch;
            }
            if (fault.enabled) {
              return {
                ...fault,
                enabled: false,
                activated_at: null,
                expires_at: null,
                config: { ...fault.default_config },
              };
            }
            return fault;
          }),
        );
      } catch {
        // Ignore transient poll errors; full refresh shows explicit error.
      }
    }, 3000);

    return () => window.clearInterval(pollId);
  }, [loadAllFaults]);

  // Tick every second to keep live expiry countdowns accurate.
  useEffect(() => {
    const timer = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const handleConfirmActivate = async () => {
    if (!pendingConfirm) {
      return;
    }
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await activateFault(
        pendingConfirm.fault.id,
        pendingConfirm.config,
        pendingConfirm.durationSeconds,
      );
      setPendingConfirm(null);
      await loadAllFaults();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to activate fault.",
      );
      setPendingConfirm(null);
    } finally {
      setIsMutating(false);
    }
  };

  const handleDeactivate = async (faultId: string) => {
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await deactivateFault(faultId);
      await loadAllFaults();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to deactivate fault.",
      );
    } finally {
      setIsMutating(false);
    }
  };

  const handleResetAll = async () => {
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await resetAllFaults();
      await loadAllFaults();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to reset active faults.",
      );
    } finally {
      setIsMutating(false);
    }
  };

  const activeFaults = faults.filter((f) => f.enabled);

  return (
    <main className="dashboard-main">
      <div className="test-env-banner" role="note">
        <strong>TEST ENVIRONMENT — CONTROLLED FAILURE INJECTION</strong>
        <span>
          CONTROLLED TEST ENVIRONMENT – Fault injection affects Demo Shop only. Environment:{" "}
          <code>{environment}</code> · Bounded parameters, automatic expiry, and zero impact on production systems.
        </span>
      </div>

      {liveTelemetry && typeof liveTelemetry.p95_latency_ms === "number" && (
        <div className="header-meta">
          <span className="meta-pill">
            RPS: <strong>{liveTelemetry.throughput_rps.toFixed(2)}</strong>
          </span>
          <span className="meta-pill">
            p95 Latency: <strong>{liveTelemetry.p95_latency_ms.toFixed(0)} ms</strong>
          </span>
          <span className="meta-pill">
            5xx Error Rate: <strong>{(liveTelemetry.error_5xx_rate * 100).toFixed(1)}%</strong>
          </span>
          <span className="meta-pill">
            DB Avg Latency: <strong>{liveTelemetry.db_avg_latency_ms.toFixed(1)} ms</strong>
          </span>
          <span className="meta-pill">
            Host CPU / Mem:{" "}
            <strong>
              {liveTelemetry.host.cpu_percent !== null
                ? `${liveTelemetry.host.cpu_percent.toFixed(1)}%`
                : "N/A"}{" "}
              /{" "}
              {liveTelemetry.host.memory_percent !== null
                ? `${liveTelemetry.host.memory_percent.toFixed(1)}%`
                : "N/A"}
            </strong>
          </span>
        </div>
      )}

      {!faultInjectionEnabled && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Fault Injection Disabled</strong>
            <span>
              Fault activation is blocked because FAULT_INJECTION_ENABLED is false
              or ENVIRONMENT ({environment}) is not local/demo/test.
            </span>
          </div>
        </div>
      )}

      {errorMessage && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Failure Lab Error</strong>
            <span>{errorMessage}</span>
          </div>
        </div>
      )}

      <section aria-labelledby="active-faults-heading">
        <div className="section-header">
          <h2 id="active-faults-heading" className="section-title">
            Active Faults ({activeFaults.length})
          </h2>
          <div className="controls-bar">
            <button
              type="button"
              className="secondary-button"
              onClick={() => void loadAllFaults()}
              disabled={isLoading || isMutating}
            >
              Refresh
            </button>
            <button
              type="button"
              className="danger-button"
              onClick={() => void handleResetAll()}
              disabled={isMutating || activeFaults.length === 0}
            >
              Reset All
            </button>
          </div>
        </div>

        {activeFaults.length === 0 ? (
          <div className="empty-panel">
            No faults are currently active. Demo Shop is operating normally.
          </div>
        ) : (
          <div className="active-faults-list">
            {activeFaults.map((fault) => {
              const remaining = formatRemainingSeconds(
                fault.expires_at,
                serverOffsetMs,
              );
              return (
                <div key={fault.id} className="active-fault-row">
                  <div>
                    <strong>
                      {fault.id}: {fault.name}
                    </strong>
                    <div className="fault-meta-line">
                      Expires in:{" "}
                      <code>{remaining !== null ? `${remaining}s` : "—"}</code>
                      {Object.entries(fault.config).map(([k, v]) => (
                        <span key={k}>
                          {" "}
                          · {k}=<code>{v}</code>
                        </span>
                      ))}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => void handleDeactivate(fault.id)}
                    disabled={isMutating}
                  >
                    Deactivate
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section aria-labelledby="fault-catalog-heading">
        <div className="section-header">
          <h2 id="fault-catalog-heading" className="section-title">
            Fault Registry
          </h2>
        </div>

        {isLoading && faults.length === 0 ? (
          <div className="empty-panel">Loading fault definitions...</div>
        ) : (
          <div className="fault-grid">
            {faults.map((fault) => {
              const paramEntries = Object.entries(fault.parameter_bounds);
              const draftConfig = paramDrafts[fault.id] ?? fault.default_config;
              const draftDuration = durationDrafts[fault.id] ?? defaultDuration;

              return (
                <article key={fault.id} className="fault-card">
                  <div className="status-card-top">
                    <h3 className="fault-card-title">
                      {fault.id} · {fault.name}
                    </h3>
                    <span
                      className={`status-badge ${
                        fault.enabled ? "status-unavailable" : "status-healthy"
                      }`}
                    >
                      {fault.enabled ? "Active" : "Inactive"}
                    </span>
                  </div>
                  {(fault.severity || fault.affected_component) && (
                    <div className="header-meta">
                      {fault.severity && (
                        <span className="meta-pill">
                          Severity: <strong>{fault.severity}</strong>
                        </span>
                      )}
                      {fault.affected_component && (
                        <span className="meta-pill">
                          Target: <strong>{fault.affected_component}</strong>
                        </span>
                      )}
                    </div>
                  )}
                  <p className="product-desc">{fault.description}</p>

                  {paramEntries.map(([paramKey, bounds]) => (
                    <div key={paramKey} className="fault-field">
                      <label
                        className="field-label"
                        htmlFor={`param-${fault.id}-${paramKey}`}
                      >
                        {paramKey} ({bounds.min} – {bounds.max})
                      </label>
                      <input
                        id={`param-${fault.id}-${paramKey}`}
                        type="number"
                        className="field-input"
                        min={bounds.min}
                        max={bounds.max}
                        step={0.1}
                        value={draftConfig[paramKey] ?? bounds.default}
                        disabled={!faultInjectionEnabled || fault.enabled || isMutating}
                        onChange={(e) => {
                          const parsed = Number.parseFloat(e.target.value);
                          setParamDrafts((prev) => ({
                            ...prev,
                            [fault.id]: {
                              ...(prev[fault.id] ?? {}),
                              [paramKey]: Number.isNaN(parsed)
                                ? bounds.default
                                : Math.min(bounds.max, Math.max(bounds.min, parsed)),
                            },
                          }));
                        }}
                      />
                    </div>
                  ))}

                  <div className="fault-field">
                    <label
                      className="field-label"
                      htmlFor={`duration-${fault.id}`}
                    >
                      Duration seconds (10 – {maxDuration})
                    </label>
                    <input
                      id={`duration-${fault.id}`}
                      type="number"
                      className="field-input"
                      min={10}
                      max={maxDuration}
                      step={10}
                      value={draftDuration}
                      disabled={!faultInjectionEnabled || fault.enabled || isMutating}
                      onChange={(e) => {
                        const parsed = Number.parseInt(e.target.value, 10);
                        setDurationDrafts((prev) => ({
                          ...prev,
                          [fault.id]: Number.isNaN(parsed)
                            ? defaultDuration
                            : Math.min(maxDuration, Math.max(10, parsed)),
                        }));
                      }}
                    />
                  </div>

                  <div className="fault-actions">
                    {fault.enabled ? (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => void handleDeactivate(fault.id)}
                        disabled={isMutating}
                      >
                        Deactivate {fault.id}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="danger-button"
                        disabled={!faultInjectionEnabled || isMutating}
                        onClick={() =>
                          setPendingConfirm({
                            fault,
                            config: draftConfig,
                            durationSeconds: draftDuration,
                          })
                        }
                      >
                        Activate {fault.id}
                      </button>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section aria-labelledby="audit-history-heading">
        <div className="section-header">
          <h2 id="audit-history-heading" className="section-title">
            Activation History
          </h2>
        </div>
        {auditHistory.length === 0 ? (
          <div className="empty-panel">No fault activations recorded yet.</div>
        ) : (
          <div className="monitor-panel">
            {auditHistory.slice(0, 20).map((entry, idx) => (
              <div key={`${entry.timestamp}-${idx}`} className="monitor-row">
                <span className="monitor-label">
                  {entry.fault_id} ({entry.action})
                </span>
                <span className="monitor-endpoint">
                  {Object.keys(entry.config).length > 0
                    ? JSON.stringify(entry.config)
                    : "default"}
                  {entry.duration_seconds ? ` · ${entry.duration_seconds}s` : ""}
                </span>
                <span className="monitor-metric">
                  {new Date(entry.timestamp).toLocaleTimeString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      {pendingConfirm && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="confirm-fault-title">
          <div className="modal-card">
            <h3 id="confirm-fault-title" className="modal-title">
              Confirm Fault Activation: {pendingConfirm.fault.id}
            </h3>
            <p className="product-desc">
              Activate <strong>{pendingConfirm.fault.name}</strong> for{" "}
              <strong>{pendingConfirm.durationSeconds} seconds</strong>?
            </p>
            <div className="modal-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => setPendingConfirm(null)}
                disabled={isMutating}
              >
                Cancel
              </button>
              <button
                type="button"
                className="danger-button"
                onClick={() => void handleConfirmActivate()}
                disabled={isMutating}
              >
                {isMutating ? "Activating..." : "Confirm Activate"}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
