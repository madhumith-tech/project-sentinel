import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  acknowledgeInsight,
  dismissInsight,
  fetchIntelligenceOverview,
  fetchOperationalInsights,
  fetchRecoveryEffectiveness,
  fetchServiceSummaries,
} from "../services/intelligenceApi";
import { getRefreshIntervalMs } from "../services/monitoringApi";

function formatPct(rate: number | null, fallback = "no data"): string {
  if (rate === null) return fallback;
  return `${Math.round(rate * 100)}%`;
}

function formatSeconds(val: number | null): string {
  if (val === null) return "—";
  if (val < 60) return `${val.toFixed(1)}s`;
  return `${(val / 60).toFixed(1)}m`;
}

function riskBadgeClass(level: string): string {
  switch (level) {
    case "HIGH":
      return "status-unavailable";
    case "MODERATE":
      return "status-unknown";
    default:
      return "status-healthy";
  }
}

export function IntelligencePage() {
  const queryClient = useQueryClient();
  const refreshMs = getRefreshIntervalMs();
  const [actor, setActor] = useState("operator");
  const [operatorToken, setOperatorToken] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const overviewQuery = useQuery({
    queryKey: ["intelligence-overview"],
    queryFn: fetchIntelligenceOverview,
    refetchInterval: refreshMs,
  });

  const effectivenessQuery = useQuery({
    queryKey: ["intelligence-effectiveness"],
    queryFn: fetchRecoveryEffectiveness,
    refetchInterval: refreshMs,
  });

  const servicesQuery = useQuery({
    queryKey: ["intelligence-services"],
    queryFn: fetchServiceSummaries,
    refetchInterval: refreshMs,
  });

  const insightsQuery = useQuery({
    queryKey: ["intelligence-insights"],
    queryFn: () => fetchOperationalInsights({ limit: 50 }),
    refetchInterval: refreshMs,
  });

  const invalidateInsights = () => {
    void queryClient.invalidateQueries({ queryKey: ["intelligence-insights"] });
    void queryClient.invalidateQueries({ queryKey: ["intelligence-overview"] });
  };

  const ackMutation = useMutation({
    mutationFn: acknowledgeInsight,
    onSuccess: () => {
      setActionError(null);
      invalidateInsights();
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Acknowledge failed.");
    },
  });

  const dismissMutation = useMutation({
    mutationFn: dismissInsight,
    onSuccess: () => {
      setActionError(null);
      invalidateInsights();
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Dismiss failed.");
    },
  });

  const handleInsightAction = (
    kind: "ack" | "dismiss",
    insightId: number,
  ) => {
    if (!actor.trim() || !operatorToken.trim()) {
      setActionError(
        "Operator name and X-Operator-Token are required to acknowledge or dismiss insights.",
      );
      return;
    }
    setActionError(null);
    if (kind === "ack") {
      ackMutation.mutate({
        insightId,
        actor: actor.trim(),
        operatorToken,
      });
    } else {
      dismissMutation.mutate({
        insightId,
        actor: actor.trim(),
        operatorToken,
      });
    }
  };

  const overview = overviewQuery.data;
  const effItems = effectivenessQuery.data?.items ?? [];
  const svcItems = servicesQuery.data?.items ?? [];
  const insightItems = insightsQuery.data?.items ?? [];
  const warningEvals = overview?.warning_evaluations ?? [];

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <h2 className="brand-title">Incident Intelligence &amp; Early Warnings</h2>
          <p className="page-subtitle">
            Advisory patterns, historical recovery effectiveness, and heuristic drift warnings ·{" "}
            {overview
              ? `Metric retention: ${overview.metric_retention_hours}h · Recurrence window: ${overview.recurrence_window_hours}h`
              : "Loading configuration..."}
          </p>
        </div>
      </div>

      {overviewQuery.isError && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Intelligence Overview Unavailable</strong>
            <span>
              {overviewQuery.error instanceof Error
                ? overviewQuery.error.message
                : "Could not load intelligence overview."}
            </span>
          </div>
        </div>
      )}

      <section aria-labelledby="intel-overview-heading">
        <h3 id="intel-overview-heading" className="section-title">
          Advisory Summary
        </h3>
        {overviewQuery.isLoading || !overview ? (
          <div className="empty-panel">Loading intelligence summary...</div>
        ) : (
          <div className="overview-grid">
            <div className="status-card">
              <div className="status-card-top">
                <span className="fault-card-title">Incidents &amp; Recurrences</span>
              </div>
              <div className="fault-meta-line">
                <strong>{overview.total_incidents}</strong> total ·{" "}
                <strong>{overview.active_incidents}</strong> active ·{" "}
                <strong>{overview.recurring_patterns}</strong> recurring patterns
              </div>
            </div>

            <div className="status-card">
              <div className="status-card-top">
                <span className="fault-card-title">Active Insights</span>
              </div>
              <div className="fault-meta-line">
                <strong>{overview.active_insights}</strong> active total ·{" "}
                <strong>{overview.active_warnings}</strong> early warnings
              </div>
            </div>

            <div className="status-card">
              <div className="status-card-top">
                <span className="fault-card-title">Verified Recovery Rate</span>
              </div>
              <div className="fault-meta-line">
                <strong>
                  {formatPct(overview.overall_verified_rate, "no data")}
                </strong>{" "}
                ({overview.verified_executions}/{overview.finished_verifications} finished,{" "}
                {overview.total_executions} executions)
              </div>
            </div>
          </div>
        )}
      </section>

      <section aria-labelledby="early-warnings-heading">
        <div className="section-header">
          <div>
            <h3 id="early-warnings-heading" className="section-title">
              Statistical Early Warning Checks
            </h3>
            <p className="page-subtitle">
              Recent vs earlier baseline comparisons below incident thresholds (heuristic, not predictive ML)
            </p>
          </div>
        </div>
        {warningEvals.length === 0 && !overviewQuery.isLoading ? (
          <div className="empty-panel">No early warning checks evaluated yet.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Service</th>
                  <th>Metric</th>
                  <th>Status</th>
                  <th>Recent vs Baseline</th>
                  <th>Samples</th>
                  <th>Explanation &amp; Operator Check</th>
                </tr>
              </thead>
              <tbody>
                {warningEvals.map((w) => (
                  <tr key={`${w.service}:${w.metric}`}>
                    <td>
                      <strong>{w.service}</strong>
                    </td>
                    <td>
                      <code>{w.metric}</code>
                    </td>
                    <td>
                      <span
                        className={`status-badge ${
                          w.status === "warning"
                            ? riskBadgeClass(w.level ?? "MODERATE")
                            : w.status === "no warning"
                              ? "status-healthy"
                              : "status-unknown"
                        }`}
                      >
                        {w.status}
                        {w.level ? ` (${w.level})` : ""}
                      </span>
                    </td>
                    <td>
                      {w.recent_value !== null ? w.recent_value.toFixed(3) : "—"} vs{" "}
                      {w.baseline_value !== null ? w.baseline_value.toFixed(3) : "—"}{" "}
                      <span className="auto-refresh-note">
                        (thresh {w.incident_threshold})
                      </span>
                    </td>
                    <td>
                      {w.recent_samples} / {w.baseline_samples}
                    </td>
                    <td>
                      <div>{w.explanation}</div>
                      {w.suggested_operator_check && (
                        <div className="auto-refresh-note">
                          Check: {w.suggested_operator_check}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="active-insights-heading">
        <div className="section-header">
          <div>
            <h3 id="active-insights-heading" className="section-title">
              Persisted Insights &amp; Warnings ({insightItems.length})
            </h3>
            <p className="page-subtitle">
              Acknowledge or dismiss requires operator token · advisory only
            </p>
          </div>
          <div className="controls-bar">
            <input
              type="text"
              className="control-input"
              aria-label="Insight Actor"
              value={actor}
              onChange={(e) => setActor(e.target.value)}
            />
            <input
              type="password"
              className="control-input"
              aria-label="Insight Operator Token"
              placeholder="Operator Token"
              value={operatorToken}
              onChange={(e) => setOperatorToken(e.target.value)}
            />
          </div>
        </div>

        {actionError && (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Insight Action Refused</strong>
              <span>{actionError}</span>
            </div>
          </div>
        )}

        {insightsQuery.isLoading ? (
          <div className="empty-panel">Loading insights...</div>
        ) : insightsQuery.isError ? (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Insights Unavailable</strong>
              <span>
                {insightsQuery.error instanceof Error
                  ? insightsQuery.error.message
                  : "Failed to load insights."}
              </span>
            </div>
          </div>
        ) : insightItems.length === 0 ? (
          <div className="empty-panel">
            No persisted warnings or recurrence insights recorded yet.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Service</th>
                  <th>Level</th>
                  <th>Status</th>
                  <th>Explanation</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {insightItems.map((ins) => (
                  <tr key={ins.id}>
                    <td>
                      <code>{ins.type}</code>
                    </td>
                    <td>
                      {ins.service}
                      {ins.incident_id && (
                        <div className="auto-refresh-note">
                          <Link to={`/incidents/${ins.incident_id}`}>
                            Incident #{ins.incident_id}
                          </Link>
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={`status-badge ${riskBadgeClass(ins.level)}`}>
                        {ins.level}
                      </span>
                    </td>
                    <td>{ins.status}</td>
                    <td>{ins.explanation}</td>
                    <td>
                      {ins.status === "ACTIVE" || ins.status === "ACKNOWLEDGED" ? (
                        <div className="controls-bar">
                          {ins.status === "ACTIVE" && (
                            <button
                              type="button"
                              className="secondary-button"
                              disabled={
                                ackMutation.isPending || dismissMutation.isPending
                              }
                              onClick={() => handleInsightAction("ack", ins.id)}
                            >
                              Acknowledge
                            </button>
                          )}
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={
                              ackMutation.isPending || dismissMutation.isPending
                            }
                            onClick={() => handleInsightAction("dismiss", ins.id)}
                          >
                            Dismiss
                          </button>
                        </div>
                      ) : (
                        <span className="auto-refresh-note">
                          {ins.actor ? `by ${ins.actor}` : "Closed"}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="recovery-effectiveness-heading">
        <div className="section-header">
          <div>
            <h3 id="recovery-effectiveness-heading" className="section-title">
              Recovery Effectiveness
            </h3>
            <p className="page-subtitle">
              Execution success vs post-recovery verification rate shown separately
            </p>
          </div>
        </div>
        {effectivenessQuery.isLoading ? (
          <div className="empty-panel">Loading recovery effectiveness...</div>
        ) : effectivenessQuery.isError ? (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Recovery Effectiveness Unavailable</strong>
              <span>
                {effectivenessQuery.error instanceof Error
                  ? effectivenessQuery.error.message
                  : "Could not load recovery effectiveness."}
              </span>
            </div>
          </div>
        ) : effItems.length === 0 ? (
          <div className="empty-panel">
            No recovery executions recorded yet (no data).
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Action</th>
                  <th>Service</th>
                  <th>Executed</th>
                  <th>Execution Succeeded</th>
                  <th>Verified</th>
                  <th>Failed</th>
                  <th>Inconclusive / Timed Out</th>
                  <th>Pending</th>
                  <th>Verified Rate</th>
                  <th>Avg Resolution</th>
                </tr>
              </thead>
              <tbody>
                {effItems.map((row) => (
                  <tr key={`${row.action}:${row.service}`}>
                    <td>
                      <code>{row.action}</code>
                    </td>
                    <td>{row.service}</td>
                    <td>{row.executed}</td>
                    <td>
                      {row.execution_succeeded} (
                      {formatPct(row.execution_success_rate, "no data")})
                    </td>
                    <td>{row.verified}</td>
                    <td>{row.failed}</td>
                    <td>{row.inconclusive_or_timed_out}</td>
                    <td>{row.pending}</td>
                    <td>
                      <strong>
                        {row.finished_verifications === 0
                          ? "no data"
                          : `${formatPct(row.verified_rate)} (${row.verified}/${row.finished_verifications})`}
                      </strong>
                      {row.data_label === "limited data" && (
                        <div className="auto-refresh-note">limited data</div>
                      )}
                    </td>
                    <td>{formatSeconds(row.avg_resolution_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="service-summary-heading">
        <div className="section-header">
          <div>
            <h3 id="service-summary-heading" className="section-title">
              Service Summary
            </h3>
            <p className="page-subtitle">
              Incident frequencies, recurrences, resolution times, and rule-based risk level
            </p>
          </div>
        </div>
        {servicesQuery.isLoading ? (
          <div className="empty-panel">Loading service summaries...</div>
        ) : servicesQuery.isError ? (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Service Summary Unavailable</strong>
              <span>
                {servicesQuery.error instanceof Error
                  ? servicesQuery.error.message
                  : "Could not load service summaries."}
              </span>
            </div>
          </div>
        ) : svcItems.length === 0 ? (
          <div className="empty-panel">
            No service incident history available yet.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Service</th>
                  <th>Incidents</th>
                  <th>Recurrences</th>
                  <th>Most Common Rule</th>
                  <th>Verified Rate</th>
                  <th>Avg / Median Resolution</th>
                  <th>Risk Level &amp; Reasons</th>
                </tr>
              </thead>
              <tbody>
                {svcItems.map((svc) => (
                  <tr key={svc.service}>
                    <td>
                      <strong>{svc.service}</strong>
                      {svc.data_label === "limited data" && (
                        <div className="auto-refresh-note">limited data</div>
                      )}
                    </td>
                    <td>{svc.incident_count}</td>
                    <td>{svc.recurrences}</td>
                    <td>
                      <code>{svc.most_common_rule ?? "—"}</code>
                    </td>
                    <td>
                      {svc.finished_verifications === 0
                        ? "no data"
                        : `${formatPct(svc.verified_rate)} (${svc.verified}/${svc.finished_verifications})`}
                    </td>
                    <td>
                      {formatSeconds(svc.avg_resolution_seconds)} /{" "}
                      {formatSeconds(svc.median_resolution_seconds)}
                    </td>
                    <td>
                      <span
                        className={`status-badge ${riskBadgeClass(svc.risk_level)}`}
                      >
                        {svc.risk_level}
                      </span>
                      <div className="auto-refresh-note">
                        {svc.risk_reasons.join(" ")}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
