import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { fetchSimilarIncidents } from "../services/intelligenceApi";

interface SimilarIncidentsPanelProps {
  incidentId: number;
}

function formatDuration(seconds: number | null): string {
  if (seconds === null) return "Unresolved";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  return `${(seconds / 60).toFixed(1)}m`;
}

export function SimilarIncidentsPanel({
  incidentId,
}: SimilarIncidentsPanelProps) {
  const similarQuery = useQuery({
    queryKey: ["similar-incidents", incidentId],
    queryFn: () => fetchSimilarIncidents(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
  });

  const data =
    similarQuery.data &&
    Array.isArray(similarQuery.data.similar_incidents)
      ? similarQuery.data
      : null;

  return (
    <section aria-labelledby="similar-incidents-heading">
      <div className="section-header">
        <div>
          <h3 id="similar-incidents-heading" className="section-title">
            Similar Past Incidents
          </h3>
          <p className="page-subtitle">
            Explainable historical match · recovery outcome · advisory only
          </p>
        </div>
        {data && (
          <div className="header-meta">
            <span
              className={`status-badge ${
                data.is_recurring ? "status-unknown" : "status-healthy"
              }`}
            >
              {data.is_recurring
                ? `Recurring (${data.recurrence_count} in ${data.recurrence_window_hours}h)`
                : "Not recurring"}
            </span>
          </div>
        )}
      </div>

      {similarQuery.isLoading ? (
        <div className="empty-panel">Loading similar past incidents...</div>
      ) : similarQuery.isError ? (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Similar Incidents Unavailable</strong>
            <span>
              {similarQuery.error instanceof Error
                ? similarQuery.error.message
                : "Could not load similar incidents."}
            </span>
          </div>
        </div>
      ) : !data || data.similar_incidents.length === 0 ? (
        <div className="empty-panel">
          No similar past incidents found in history.
        </div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Incident</th>
                <th>Score</th>
                <th>Matching Factors</th>
                <th>Recovery Action</th>
                <th>Execution</th>
                <th>Verification</th>
                <th>Resolution</th>
              </tr>
            </thead>
            <tbody>
              {data.similar_incidents.map((item) => (
                <tr key={item.incident_id}>
                  <td>
                    <Link to={`/incidents/${item.incident_id}`}>
                      #{item.incident_id} · {item.title}
                    </Link>
                    <div className="auto-refresh-note">
                      {item.rule_id} · {item.affected_service}
                    </div>
                  </td>
                  <td>
                    <strong>{Math.round(item.score * 100)}%</strong>
                  </td>
                  <td>{item.matching_factors.join("; ")}</td>
                  <td>
                    <code>{item.recovery_action ?? "None"}</code>
                  </td>
                  <td>{item.execution_status ?? "—"}</td>
                  <td>{item.verification_status ?? "—"}</td>
                  <td>{formatDuration(item.resolution_seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
