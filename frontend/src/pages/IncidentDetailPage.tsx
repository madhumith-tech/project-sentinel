import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import {
  acknowledgeIncident,
  fetchIncidentDetail,
  fetchIncidentEvidence,
  fetchIncidentTimeline,
  getRefreshIntervalMs,
} from "../services/monitoringApi";

export function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const incidentId = Number(id);
  const queryClient = useQueryClient();
  const refreshMs = getRefreshIntervalMs();

  const detailQuery = useQuery({
    queryKey: ["incident", incidentId],
    queryFn: () => fetchIncidentDetail(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const timelineQuery = useQuery({
    queryKey: ["incident-timeline", incidentId],
    queryFn: () => fetchIncidentTimeline(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const evidenceQuery = useQuery({
    queryKey: ["incident-evidence", incidentId],
    queryFn: () => fetchIncidentEvidence(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const ackMutation = useMutation({
    mutationFn: () => acknowledgeIncident(incidentId, "operator"),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["incident", incidentId] });
      void queryClient.invalidateQueries({
        queryKey: ["incident-timeline", incidentId],
      });
      void queryClient.invalidateQueries({ queryKey: ["incidents"] });
    },
  });

  if (detailQuery.isLoading) {
    return (
      <main className="dashboard-main">
        <div className="empty-panel">Loading incident #{id}...</div>
      </main>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <main className="dashboard-main">
        <div className="alert-banner" role="alert">
          <div>
            <strong>Incident Unavailable</strong>
            <span>
              {detailQuery.error instanceof Error
                ? detailQuery.error.message
                : "Could not load incident details."}
            </span>
          </div>
        </div>
      </main>
    );
  }

  const incident = detailQuery.data;
  const canAcknowledge = incident.status === "OPEN";

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <Link to="/incidents" className="auto-refresh-note">
            ← Back to Incidents
          </Link>
          <h2 className="brand-title" style={{ marginTop: "0.35rem" }}>
            #{incident.id} · {incident.title}
          </h2>
          <p className="page-subtitle">{incident.description}</p>
        </div>

        <button
          type="button"
          className="refresh-button"
          disabled={!canAcknowledge || ackMutation.isPending}
          onClick={() => ackMutation.mutate()}
        >
          {ackMutation.isPending
            ? "Acknowledging..."
            : incident.status === "OPEN"
              ? "Acknowledge"
              : incident.status === "ACKNOWLEDGED"
                ? "Acknowledged"
                : "Resolved"}
        </button>
      </div>

      {ackMutation.isError && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Acknowledge Failed</strong>
            <span>
              {ackMutation.error instanceof Error
                ? ackMutation.error.message
                : "Failed to acknowledge incident."}
            </span>
          </div>
        </div>
      )}

      <div className="monitor-panel">
        <div className="monitor-row">
          <span className="monitor-label">Status &amp; Severity</span>
          <span className="monitor-endpoint">
            {incident.status} · {incident.severity}
          </span>
          <span className="monitor-metric">Rule {incident.rule_id}</span>
        </div>
        <div className="monitor-row">
          <span className="monitor-label">Service / Component</span>
          <span className="monitor-endpoint">
            {incident.affected_service} / {incident.affected_component}
          </span>
          <span className="monitor-metric">
            Peak: {incident.peak_value !== null ? incident.peak_value : "—"}
          </span>
        </div>
        <div className="monitor-row">
          <span className="monitor-label">Lifecycle Timestamps</span>
          <span className="monitor-endpoint">
            Started: {new Date(incident.started_at).toLocaleString()} · Last observed:{" "}
            {new Date(incident.last_observed_at).toLocaleString()}
          </span>
          <span className="monitor-metric">
            {incident.resolved_at
              ? `Resolved: ${new Date(incident.resolved_at).toLocaleString()}`
              : incident.acknowledged_at
                ? `Ack by ${incident.acknowledged_by}`
                : "Active"}
          </span>
        </div>
      </div>

      <section aria-labelledby="timeline-heading">
        <div className="section-header">
          <h3 id="timeline-heading" className="section-title">
            Timeline
          </h3>
        </div>
        {timelineQuery.isLoading ? (
          <div className="empty-panel">Loading timeline...</div>
        ) : (
          <div className="monitor-panel">
            {(timelineQuery.data?.events ?? []).map((ev) => (
              <div key={ev.id} className="monitor-row">
                <span className="monitor-label">{ev.event_type}</span>
                <span className="monitor-endpoint">{ev.message}</span>
                <span className="monitor-metric">
                  {new Date(ev.occurred_at).toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section aria-labelledby="evidence-heading">
        <div className="section-header">
          <h3 id="evidence-heading" className="section-title">
            Captured Evidence
          </h3>
        </div>
        {evidenceQuery.isLoading ? (
          <div className="empty-panel">Loading evidence...</div>
        ) : (
          <div className="evidence-list">
            {(evidenceQuery.data?.items ?? []).map((item) => {
              const observed = item.data?.observed_value;
              const threshold = item.data?.threshold;
              return (
                <article key={item.id} className="status-card">
                  <div className="status-card-top">
                    <h4 className="fault-card-title">
                      <code>{item.evidence_ref}</code> · {item.kind}
                    </h4>
                    <span
                      className={`status-badge ${
                        item.is_current ? "status-healthy" : "status-unknown"
                      }`}
                    >
                      {item.is_current ? "current" : "historical"}
                    </span>
                  </div>
                  <p className="status-card-detail">{item.summary}</p>
                  {(observed !== undefined || threshold !== undefined) && (
                    <div className="fault-meta-line">
                      Observed: <code>{String(observed ?? "—")}</code> vs Threshold:{" "}
                      <code>{String(threshold ?? "—")}</code>
                    </div>
                  )}
                  <pre className="evidence-json">
                    {JSON.stringify(item.data, null, 2)}
                  </pre>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </main>
  );
}
