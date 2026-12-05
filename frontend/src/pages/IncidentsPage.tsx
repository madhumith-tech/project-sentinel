import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { fetchIncidents, getRefreshIntervalMs } from "../services/monitoringApi";

const PAGE_LIMIT = 20;

function formatDuration(startedIso: string, resolvedIso: string | null, nowMs: number): string {
  const start = Date.parse(startedIso);
  const end = resolvedIso ? Date.parse(resolvedIso) : nowMs;
  if (Number.isNaN(start) || Number.isNaN(end)) {
    return "—";
  }
  const sec = Math.max(0, Math.floor((end - start) / 1000));
  if (sec < 60) {
    return `${sec}s`;
  }
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${mins}m ${rem}s`;
}

export function IncidentsPage() {
  const [severity, setSeverity] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [service, setService] = useState<string>("");
  const [offset, setOffset] = useState<number>(0);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const refreshMs = getRefreshIntervalMs();

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const query = useQuery({
    queryKey: ["incidents", severity, statusFilter, service, offset],
    queryFn: () =>
      fetchIncidents({
        severity: severity || undefined,
        status: statusFilter || undefined,
        service: service || undefined,
        limit: PAGE_LIMIT,
        offset,
      }),
    refetchInterval: refreshMs,
  });

  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <h2 className="section-title">Incidents</h2>
          <p className="page-subtitle">
            Rule-detected incidents persisted in the Sentinel database.
          </p>
        </div>
        <div className="quick-chips" role="group" aria-label="Quick Filters">
          <button
            type="button"
            className={`secondary-button ${!severity && !statusFilter ? "nav-link-active" : ""}`}
            onClick={() => {
              setSeverity("");
              setStatusFilter("");
              setService("");
              setOffset(0);
            }}
          >
            All
          </button>
          <button
            type="button"
            className={`secondary-button ${statusFilter === "OPEN" ? "nav-link-active" : ""}`}
            onClick={() => {
              setStatusFilter("OPEN");
              setOffset(0);
            }}
          >
            Active
          </button>
          <button
            type="button"
            className={`secondary-button ${statusFilter === "RESOLVED" ? "nav-link-active" : ""}`}
            onClick={() => {
              setStatusFilter("RESOLVED");
              setOffset(0);
            }}
          >
            Resolved
          </button>
          {(["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const).map((lvl) => (
            <button
              key={lvl}
              type="button"
              className={`secondary-button ${severity === lvl ? "nav-link-active" : ""}`}
              onClick={() => {
                setSeverity(lvl);
                setOffset(0);
              }}
            >
              {lvl}
            </button>
          ))}
        </div>
      </div>

      <div className="filter-bar">
        <div>
          <label className="field-label" htmlFor="filter-severity">
            Severity
          </label>
          <select
            id="filter-severity"
            className="field-input"
            value={severity}
            onChange={(e) => {
              setSeverity(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All Severities</option>
            <option value="CRITICAL">CRITICAL</option>
            <option value="HIGH">HIGH</option>
            <option value="MEDIUM">MEDIUM</option>
            <option value="LOW">LOW</option>
          </select>
        </div>

        <div>
          <label className="field-label" htmlFor="filter-status">
            Status
          </label>
          <select
            id="filter-status"
            className="field-input"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All Statuses</option>
            <option value="OPEN">OPEN</option>
            <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
            <option value="RESOLVED">RESOLVED</option>
          </select>
        </div>

        <div>
          <label className="field-label" htmlFor="filter-service">
            Service
          </label>
          <select
            id="filter-service"
            className="field-input"
            value={service}
            onChange={(e) => {
              setService(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All Services</option>
            <option value="demo-shop">demo-shop</option>
            <option value="product-api">product-api</option>
            <option value="payment-api">payment-api</option>
          </select>
        </div>
      </div>

      {query.isLoading ? (
        <div className="empty-panel">Loading incidents...</div>
      ) : query.isError ? (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Failed to Load Incidents</strong>
            <span>
              {query.error instanceof Error
                ? query.error.message
                : "Unable to query Sentinel incidents."}
            </span>
          </div>
        </div>
      ) : items.length === 0 ? (
        <div className="empty-panel">No incidents match the current filters.</div>
      ) : (
        <>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Rule</th>
                  <th>Severity</th>
                  <th>Status</th>
                  <th>Service / Component</th>
                  <th>Started</th>
                  <th>Last Observed</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {items.map((inc) => (
                  <tr key={inc.id}>
                    <td>
                      <Link to={`/incidents/${inc.id}`} className="table-link">
                        {inc.title}
                      </Link>
                    </td>
                    <td>
                      <code>{inc.rule_id}</code>
                    </td>
                    <td>{inc.severity}</td>
                    <td>
                      <span
                        className={`status-badge ${
                          inc.status === "RESOLVED"
                            ? "status-healthy"
                            : inc.status === "ACKNOWLEDGED"
                              ? "status-unknown"
                              : "status-unavailable"
                        }`}
                      >
                        {inc.status}
                      </span>
                    </td>
                    <td>
                      {inc.affected_service} / {inc.affected_component}
                    </td>
                    <td>{new Date(inc.started_at).toLocaleString()}</td>
                    <td>{new Date(inc.last_observed_at).toLocaleString()}</td>
                    <td>
                      <code>
                        {formatDuration(inc.started_at, inc.resolved_at, nowMs)}
                      </code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="controls-bar" style={{ justifyContent: "space-between" }}>
            <span className="auto-refresh-note">
              Showing {offset + 1}–{Math.min(offset + items.length, total)} of{" "}
              {total}
            </span>
            <div className="controls-bar">
              <button
                type="button"
                className="secondary-button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_LIMIT))}
              >
                Previous
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={offset + PAGE_LIMIT >= total}
                onClick={() => setOffset(offset + PAGE_LIMIT)}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </main>
  );
}
