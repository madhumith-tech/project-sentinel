import { useQuery } from "@tanstack/react-query";
import { fetchIncidentJourney } from "../services/monitoringApi";
import type { IncidentJourneyStage } from "../types/monitoring";

interface IncidentJourneyPanelProps {
  incidentId: number;
  incidentStatus: string;
  refreshMs: number;
}

function stageBadgeClass(status: IncidentJourneyStage["status"]): string {
  switch (status) {
    case "COMPLETED":
      return "status-healthy";
    case "RUNNING":
      return "status-loading";
    case "FAILED":
      return "status-unavailable";
    case "SKIPPED":
      return "status-unknown";
    default:
      return "status-unknown";
  }
}

export function IncidentJourneyPanel({
  incidentId,
  incidentStatus,
  refreshMs,
}: IncidentJourneyPanelProps) {
  const journeyQuery = useQuery({
    queryKey: ["incident-journey", incidentId],
    queryFn: () => fetchIncidentJourney(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: incidentStatus === "RESOLVED" ? refreshMs : 2500,
    retry: false,
  });

  const data = journeyQuery.data;
  if (!data || !Array.isArray(data.stages) || data.stages.length === 0) {
    return null;
  }

  return (
    <section aria-labelledby="incident-journey-heading">
      <div className="section-header">
        <div>
          <h3 id="incident-journey-heading" className="section-title">
            SENTINEL LIVE INCIDENT JOURNEY
          </h3>
          <p className="page-subtitle">
            Real-time 11-stage autonomous operational progression · Current:{" "}
            <code>{data.current_stage}</code>
          </p>
        </div>
        <span
          className={`status-badge ${
            data.incident_status === "RESOLVED" ? "status-healthy" : "status-loading"
          }`}
        >
          {data.incident_status}
        </span>
      </div>

      <div className="journey-grid">
        {data.stages.map((stage) => (
          <div
            key={stage.key}
            className={`journey-step ${
              stage.status === "COMPLETED"
                ? "journey-step-done"
                : stage.status === "RUNNING"
                  ? "journey-step-running"
                  : stage.status === "FAILED"
                    ? "journey-step-failed"
                    : "journey-step-pending"
            }`}
          >
            <div className="journey-step-top">
              <span className="journey-step-num">#{stage.stage_number}</span>
              <span className={`status-badge ${stageBadgeClass(stage.status)}`}>
                {stage.status}
              </span>
            </div>
            <div className="journey-step-title">{stage.title}</div>
            <div className="journey-step-summary">{stage.summary}</div>
            {stage.timestamp && (
              <div className="journey-step-time">
                {new Date(stage.timestamp).toLocaleTimeString()}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
