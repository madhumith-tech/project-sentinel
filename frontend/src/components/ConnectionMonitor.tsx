import type { SystemSnapshot } from "../types/health";

interface ConnectionMonitorProps {
  snapshot: SystemSnapshot | null;
  isLoading: boolean;
}

function formatTimestamp(isoTimestamp: string | null): string {
  if (!isoTimestamp) {
    return "—";
  }
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) {
    return isoTimestamp;
  }
  return date.toLocaleString();
}

export function ConnectionMonitor({
  snapshot,
  isLoading,
}: ConnectionMonitorProps) {
  const backendReachable = snapshot?.backendStatus === "healthy";
  const dbDuration =
    snapshot?.databaseDurationMs !== null && snapshot?.databaseDurationMs !== undefined
      ? `${snapshot.databaseDurationMs.toFixed(2)} ms`
      : "—";

  return (
    <section aria-labelledby="connection-monitor-heading">
      <div className="section-header">
        <h2 id="connection-monitor-heading" className="section-title">
          Connection Monitoring
        </h2>
      </div>

      <div className="monitor-panel">
        <div className="monitor-row">
          <span className="monitor-label">API Base URL</span>
          <span className="monitor-endpoint">
            {snapshot?.apiBaseUrl ?? "Configured via VITE_API_BASE_URL"}
          </span>
          <span className="monitor-metric">
            {isLoading && !snapshot
              ? "Probing..."
              : backendReachable
                ? "Connected"
                : "Unreachable"}
          </span>
        </div>

        <div className="monitor-row">
          <span className="monitor-label">Service Metadata</span>
          <span className="monitor-endpoint">GET /</span>
          <span className="monitor-metric">
            {backendReachable
              ? `${snapshot.appName} (${snapshot.version})`
              : "No response"}
          </span>
        </div>

        <div className="monitor-row">
          <span className="monitor-label">Process Liveness</span>
          <span className="monitor-endpoint">GET /api/v1/health/live</span>
          <span className="monitor-metric">
            {backendReachable ? "HTTP 200 (ok)" : "Backend unreachable"}
          </span>
        </div>

        <div className="monitor-row">
          <span className="monitor-label">Database Readiness</span>
          <span className="monitor-endpoint">GET /api/v1/health/ready</span>
          <span className="monitor-metric">
            {!snapshot
              ? "Checking..."
              : snapshot.backendStatus === "unreachable"
                ? "Unknown (backend unreachable)"
                : snapshot.databaseStatus === "healthy"
                  ? `HTTP 200 (SELECT 1: ${dbDuration})`
                  : `HTTP 503 (unavailable, ${dbDuration})`}
          </span>
        </div>

        <div className="monitor-row">
          <span className="monitor-label">Database Check Duration</span>
          <span className="monitor-endpoint">PostgreSQL SELECT 1</span>
          <span className="monitor-metric">{dbDuration}</span>
        </div>

        <div className="monitor-row">
          <span className="monitor-label">Last Checked</span>
          <span className="monitor-endpoint">Client poll timestamp</span>
          <span className="monitor-metric">
            {snapshot ? formatTimestamp(snapshot.lastCheckedAt) : "Checking..."}
          </span>
        </div>
      </div>
    </section>
  );
}
