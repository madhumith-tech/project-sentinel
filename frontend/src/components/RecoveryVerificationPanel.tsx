import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  fetchIncidentVerification,
  retryExecutionVerification,
} from "../services/recoveryVerificationApi";
import type {
  ObservationResult,
  RecoveryVerificationRun,
  VerificationObservation,
} from "../types/recoveryVerification";

interface RecoveryVerificationPanelProps {
  incidentId: number;
  refreshMs: number;
}

function verificationBadgeClass(status: string | null | undefined): string {
  switch (status) {
    case "VERIFIED":
      return "status-healthy";
    case "FAILED":
      return "status-unavailable";
    case "PENDING":
    case "VERIFYING":
      return "status-loading";
    default:
      return "status-unknown";
  }
}

function execBadgeClass(status: string | null | undefined): string {
  switch (status) {
    case "SUCCEEDED":
      return "status-healthy";
    case "FAILED":
      return "status-unavailable";
    case "QUEUED":
    case "RUNNING":
      return "status-loading";
    default:
      return "status-unknown";
  }
}

function observationBadgeClass(res: ObservationResult): string {
  switch (res) {
    case "PASS":
      return "status-healthy";
    case "FAIL":
      return "status-unavailable";
    default:
      return "status-unknown";
  }
}

function latestCycleObservations(
  run: RecoveryVerificationRun | null,
): VerificationObservation[] {
  if (!run || !Array.isArray(run.observations) || run.observations.length === 0) {
    return [];
  }
  const maxCycle = Math.max(...run.observations.map((o) => o.cycle_number));
  return run.observations.filter((o) => o.cycle_number === maxCycle);
}

export function RecoveryVerificationPanel({
  incidentId,
  refreshMs,
}: RecoveryVerificationPanelProps) {
  const queryClient = useQueryClient();
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [retryActor, setRetryActor] = useState("operator");
  const [retryToken, setRetryToken] = useState("");
  const [retryReason, setRetryReason] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const verificationQuery = useQuery({
    queryKey: ["incident-verification", incidentId],
    queryFn: () => fetchIncidentVerification(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: (query) => {
      const data = query.state.data;
      const status = data?.latest?.status;
      if (status === "PENDING" || status === "VERIFYING") {
        return 2000;
      }
      return refreshMs;
    },
  });

  const retryMutation = useMutation({
    mutationFn: retryExecutionVerification,
    onSuccess: (createdRun) => {
      setValidationError(null);
      setSelectedRunId(createdRun.id);
      void queryClient.invalidateQueries({
        queryKey: ["incident-verification", incidentId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["incident-timeline", incidentId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["incident-recovery-plans", incidentId],
      });
    },
  });

  const detail =
    verificationQuery.data &&
    typeof verificationQuery.data.incident_id === "number"
      ? verificationQuery.data
      : null;

  const history = detail?.history ?? [];
  const selectedRun =
    history.find((r) => r.id === selectedRunId) ?? detail?.latest ?? null;
  const latestChecks = latestCycleObservations(selectedRun);

  const retryError =
    validationError ??
    (retryMutation.isError && retryMutation.error instanceof Error
      ? retryMutation.error.message
      : null);

  const handleRetry = () => {
    if (!detail?.execution_id) return;
    if (!retryActor.trim() || !retryToken.trim()) {
      setValidationError(
        "Operator name and operator token are required to retry verification.",
      );
      return;
    }
    setValidationError(null);
    retryMutation.mutate({
      executionId: detail.execution_id,
      actor: retryActor.trim(),
      reason: retryReason.trim() || undefined,
      operatorToken: retryToken,
    });
  };

  return (
    <section aria-labelledby="recovery-verification-heading">
      <div className="section-header">
        <div>
          <h3 id="recovery-verification-heading" className="section-title">
            Recovery Verification
          </h3>
          <p className="page-subtitle">
            Closed-loop health streak · Phase 2 resolution check · execution vs verification separated
          </p>
        </div>
      </div>

      {verificationQuery.isLoading ? (
        <div className="empty-panel">Loading verification status...</div>
      ) : verificationQuery.isError ? (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Verification Status Unavailable</strong>
            <span>
              {verificationQuery.error instanceof Error
                ? verificationQuery.error.message
                : "Could not load verification status."}
            </span>
          </div>
        </div>
      ) : !detail || detail.execution_id === null ? (
        <div className="empty-panel">
          No recovery execution recorded yet. Automated verification begins once a
          recovery execution succeeds.
        </div>
      ) : (
        <div className="ai-panel">
          <div className="ai-header-bar">
            <div className="header-meta">
              <span className={`status-badge ${execBadgeClass(detail.execution_status)}`}>
                Execution: {detail.execution_status}
              </span>
              <span
                className={`status-badge ${verificationBadgeClass(
                  selectedRun?.status ?? detail.execution_verification_status,
                )}`}
              >
                Verification:{" "}
                {selectedRun?.status ?? detail.execution_verification_status ?? "NOT_VERIFIED"}
              </span>
              {detail.outcome_label && (
                <span
                  className={`status-badge ${
                    detail.outcome_label === "RECOVERED"
                      ? "status-healthy"
                      : detail.outcome_label === "RECOVERY FAILED"
                        ? "status-unavailable"
                        : "status-loading"
                  }`}
                >
                  {detail.outcome_label}
                </span>
              )}
              {selectedRun && (
                <span className="meta-pill">
                  Run:{" "}
                  <strong>
                    #{selectedRun.run_number} / {detail.max_runs}
                  </strong>
                </span>
              )}
            </div>
            {selectedRun && (
              <span className="meta-pill">
                Streak:{" "}
                <strong>
                  {selectedRun.current_streak} / {selectedRun.required_passes}
                </strong>
              </span>
            )}
          </div>

          {!selectedRun ? (
            <div className="empty-panel">
              {detail.retry_disabled_reason ??
                "Verification has not run for this execution."}
            </div>
          ) : (
            <>
              <div className="status-card">
                <div className="status-card-top">
                  <h4 className="fault-card-title">Verification Progress</h4>
                  <span className="auto-refresh-note">
                    {selectedRun.passed_checks} / {selectedRun.total_checks} checks passed
                  </span>
                </div>
                <div className="fault-meta-line">
                  Target: <code>{detail.execution_target ?? "demo-shop"}</code> · Action:{" "}
                  <code>{detail.execution_action ?? "—"}</code> · Deadline:{" "}
                  {new Date(selectedRun.deadline_at).toLocaleString()}
                </div>
                {selectedRun.failure_reason && (
                  <div
                    className="alert-banner"
                    role="alert"
                    style={{ marginTop: "0.5rem" }}
                  >
                    <div>
                      <strong>Verification Outcome ({selectedRun.status})</strong>
                      <span>{selectedRun.failure_reason}</span>
                    </div>
                  </div>
                )}
              </div>

              {detail.next_suggested_action && (
                <div className="status-card">
                  <h4 className="fault-card-title">Next Suggested Action</h4>
                  <p className="status-card-detail" style={{ color: "var(--text-primary)" }}>
                    {detail.next_suggested_action}
                  </p>
                </div>
              )}

              {Array.isArray(detail.before_after_metrics) &&
                detail.before_after_metrics.length > 0 && (
                  <div className="status-card">
                    <h4 className="fault-card-title">
                      Before vs After Remediation Metrics
                    </h4>
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Metric</th>
                            <th>Service</th>
                            <th>Before</th>
                            <th>After</th>
                            <th>Delta</th>
                          </tr>
                        </thead>
                        <tbody>
                          {detail.before_after_metrics.map((row) => (
                            <tr key={`${row.metric_name}-${row.service ?? "global"}`}>
                              <td>
                                <code>{row.metric_name}</code>
                              </td>
                              <td>{row.service ?? "demo-shop"}</td>
                              <td>
                                <code>
                                  {row.before_value !== null
                                    ? `${row.before_value}${row.unit ? ` ${row.unit}` : ""}`
                                    : "—"}
                                </code>
                              </td>
                              <td>
                                <code>
                                  {row.after_value !== null
                                    ? `${row.after_value}${row.unit ? ` ${row.unit}` : ""}`
                                    : "—"}
                                </code>
                              </td>
                              <td>
                                <span
                                  className={`status-badge ${
                                    row.improved === true
                                      ? "status-healthy"
                                      : row.improved === false
                                        ? "status-unavailable"
                                        : "status-unknown"
                                  }`}
                                >
                                  {row.delta !== null
                                    ? `${row.delta > 0 ? "+" : ""}${row.delta}`
                                    : "—"}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

              <div className="status-card">
                <h4 className="fault-card-title">
                  Latest Observation Checks ({latestChecks.length})
                </h4>
                {latestChecks.length === 0 ? (
                  <p className="status-card-detail">
                    Waiting for first observation cycle...
                  </p>
                ) : (
                  <div className="monitor-panel">
                    {latestChecks.map((obs) => (
                      <div key={obs.id} className="monitor-row">
                        <span className="monitor-label">{obs.check_type}</span>
                        <span className="monitor-endpoint">
                          <div>
                            <strong>Observed:</strong> {obs.observed_value ?? "—"}
                          </div>
                          <div className="auto-refresh-note">
                            <strong>Expected:</strong> {obs.expected_condition}
                          </div>
                        </span>
                        <span
                          className={`status-badge ${observationBadgeClass(obs.result)}`}
                        >
                          {obs.result}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}

          {detail.can_retry && (
            <div className="status-card">
              <h4 className="fault-card-title">Retry Verification Only</h4>
              <p className="fault-meta-line">
                Re-evaluates health checks without executing any container action.
              </p>
              {retryError && (
                <div
                  className="alert-banner"
                  role="alert"
                  style={{ marginBottom: "0.5rem" }}
                >
                  <div>
                    <strong>Retry Refused</strong>
                    <span>{retryError}</span>
                  </div>
                </div>
              )}
              <div className="controls-bar">
                <label className="control-label">
                  Actor
                  <input
                    type="text"
                    className="control-input"
                    aria-label="Retry Actor"
                    value={retryActor}
                    onChange={(e) => setRetryActor(e.target.value)}
                  />
                </label>
                <label className="control-label">
                  Operator Token
                  <input
                    type="password"
                    className="control-input"
                    aria-label="Retry Operator Token"
                    placeholder="Enter X-Operator-Token"
                    value={retryToken}
                    onChange={(e) => setRetryToken(e.target.value)}
                  />
                </label>
                <label className="control-label">
                  Reason
                  <input
                    type="text"
                    className="control-input"
                    aria-label="Retry Reason"
                    placeholder="Optional note"
                    value={retryReason}
                    onChange={(e) => setRetryReason(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="refresh-button"
                  disabled={retryMutation.isPending}
                  onClick={handleRetry}
                >
                  {retryMutation.isPending ? "Retrying..." : "Retry Verification"}
                </button>
              </div>
            </div>
          )}

          {history.length > 1 && (
            <div className="status-card">
              <h4 className="fault-card-title">
                Verification Run History ({history.length})
              </h4>
              <div className="monitor-panel">
                {history.map((run) => (
                  <div key={run.id} className="monitor-row">
                    <span className="monitor-label">
                      Run #{run.run_number} · {run.status}
                    </span>
                    <span className="monitor-endpoint">
                      Streak {run.current_streak}/{run.required_passes} ·{" "}
                      {run.passed_checks}/{run.total_checks} checks passed
                    </span>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => setSelectedRunId(run.id)}
                    >
                      {selectedRun?.id === run.id ? "Viewing" : "View"}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
