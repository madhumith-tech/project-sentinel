import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ConnectionMonitor } from "../components/ConnectionMonitor";
import { StatusCard } from "../components/StatusCard";
import { fetchDemoShopHealth } from "../services/demoShopApi";
import { fetchSystemSnapshot } from "../services/healthApi";
import { fetchMonitoringOverview } from "../services/monitoringApi";
import type { DemoShopStatusSnapshot } from "../types/demoShop";
import type { ComponentHealth, SystemSnapshot } from "../types/health";
import type {
  HealthLabel,
  LatestMetricValue,
  MonitoringOverviewResponse,
} from "../types/monitoring";

const AUTO_REFRESH_INTERVAL_MS = 10_000;

interface DashboardPageProps {
  onHeaderMetaUpdate?: (meta: {
    appName: string | null;
    version: string | null;
    environment: string | null;
    isLoading: boolean;
  }) => void;
}

function mapDemoShopStateToCardHealth(
  state: string | undefined,
  isInitialLoading: boolean,
): ComponentHealth {
  if (isInitialLoading) {
    return "loading";
  }
  if (state === "ok" || state === "healthy") {
    return "healthy";
  }
  if (state === "degraded" || state === "unknown" || state === "unreachable") {
    return "unknown";
  }
  return "unavailable";
}

function labelForHealth(state: HealthLabel | undefined): string {
  switch (state) {
    case "healthy":
      return "Healthy";
    case "degraded":
      return "Degraded";
    case "unavailable":
      return "Unavailable";
    default:
      return "Unknown";
  }
}

function findMetric(
  metrics: LatestMetricValue[],
  metricName: string,
  service?: string,
): LatestMetricValue | undefined {
  return metrics.find(
    (m) =>
      m.metric_name === metricName &&
      (service === undefined || m.labels.service === service),
  );
}

function formatMetricSummary(
  entry: LatestMetricValue | undefined,
  formatter: (v: number) => string,
): string {
  if (!entry) {
    return "Unknown";
  }
  if (entry.value === null) {
    if (entry.reason === "no_recent_traffic") {
      return "No recent traffic — latency and error rate cannot be measured";
    }
    if (entry.reason === "stale") {
      return "Unknown (monitoring data stale)";
    }
    return "Unavailable";
  }
  return formatter(entry.value);
}

export function DashboardPage({ onHeaderMetaUpdate }: DashboardPageProps) {
  const [snapshot, setSnapshot] = useState<SystemSnapshot | null>(null);
  const [demoShopSnapshot, setDemoShopSnapshot] =
    useState<DemoShopStatusSnapshot | null>(null);
  const [overview, setOverview] = useState<MonitoringOverviewResponse | null>(
    null,
  );
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const loadHealth = useCallback(async () => {
    setIsLoading(true);
    try {
      const [sentinelResult, demoShopResult, overviewResult] = await Promise.all([
        fetchSystemSnapshot(),
        fetchDemoShopHealth(),
        fetchMonitoringOverview().catch(() => null),
      ]);
      setSnapshot(sentinelResult);
      setDemoShopSnapshot(demoShopResult);
      if (
        overviewResult &&
        typeof overviewResult === "object" &&
        "collector" in overviewResult &&
        "active_incidents" in overviewResult
      ) {
        setOverview(overviewResult);
      } else {
        setOverview(null);
      }
      onHeaderMetaUpdate?.({
        appName: sentinelResult.appName,
        version: sentinelResult.version,
        environment: sentinelResult.environment,
        isLoading: false,
      });
    } finally {
      setIsLoading(false);
    }
  }, [onHeaderMetaUpdate]);

  useEffect(() => {
    void loadHealth();
    const intervalId = window.setInterval(() => {
      void loadHealth();
    }, AUTO_REFRESH_INTERVAL_MS);
    return () => window.clearInterval(intervalId);
  }, [loadHealth]);

  const isInitialLoading = isLoading && snapshot === null;

  const backendState: ComponentHealth = isInitialLoading
    ? "loading"
    : snapshot?.backendStatus === "healthy"
      ? "healthy"
      : "unavailable";

  const databaseState: ComponentHealth = isInitialLoading
    ? "loading"
    : snapshot?.databaseStatus === "healthy"
      ? "healthy"
      : snapshot?.databaseStatus === "unavailable"
        ? "unavailable"
        : "unknown";

  const readinessState: ComponentHealth = isInitialLoading
    ? "loading"
    : snapshot?.overallReadiness === "ready"
      ? "healthy"
      : snapshot?.overallReadiness === "degraded"
        ? "unavailable"
        : "unknown";

  const demoShopInitialLoading = isLoading && demoShopSnapshot === null;
  const demoShopReachable = demoShopSnapshot?.reachable ?? false;

  const collectorStale = overview?.collector.stale ?? false;
  const collectorHealthy =
    overview?.collector.running &&
    !collectorStale &&
    overview.collector.consecutive_failures === 0;

  const prodErrorMetric = overview
    ? findMetric(overview.latest_metrics, "http_error_rate", "product-api")
    : undefined;
  const payErrorMetric = overview
    ? findMetric(overview.latest_metrics, "http_error_rate", "payment-api")
    : undefined;
  const prodLatencyMetric = overview
    ? findMetric(overview.latest_metrics, "http_latency_p95_seconds", "product-api")
    : undefined;
  const payLatencyMetric = overview
    ? findMetric(overview.latest_metrics, "http_latency_p95_seconds", "payment-api")
    : undefined;
  const dbProbeMetric = overview
    ? findMetric(overview.latest_metrics, "db_health_latency_ms")
    : undefined;
  const dbQueryMetric = overview
    ? findMetric(overview.latest_metrics, "db_query_latency_p95_seconds")
    : undefined;

  return (
    <main className="dashboard-main">
      {snapshot?.errorMessage && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>
              {snapshot.backendStatus === "unreachable"
                ? "Backend Unreachable"
                : "Database Unavailable"}
            </strong>
            <span>{snapshot.errorMessage}</span>
          </div>
        </div>
      )}

      {overview?.collector.stale && (
        <div className="test-env-banner" role="status">
          <strong>Monitoring Data Stale</strong>
          <span>
            monitoring data stale since{" "}
            {overview.collector.stale_since
              ? new Date(overview.collector.stale_since).toLocaleString()
              : "startup"}
            {" — "}Demo Shop metrics marked Unknown.
          </span>
        </div>
      )}

      <section aria-labelledby="system-overview-heading">
        <div className="section-header">
          <h2 id="system-overview-heading" className="section-title">
            System Overview
          </h2>
          <div className="controls-bar">
            <span className="auto-refresh-note">Auto-refresh: 10s</span>
            <button
              type="button"
              className="refresh-button"
              onClick={() => void loadHealth()}
              disabled={isLoading}
            >
              {isLoading ? "Checking..." : "Refresh"}
            </button>
          </div>
        </div>

        <div className="overview-grid">
          <StatusCard
            title="Backend Status"
            state={backendState}
            badgeText={
              isInitialLoading
                ? "Loading"
                : snapshot?.backendStatus === "healthy"
                  ? "Healthy"
                  : "Unreachable"
            }
            primaryValue={
              isInitialLoading
                ? "Checking API..."
                : snapshot?.backendStatus === "healthy"
                  ? "Operational"
                  : "Backend unreachable"
            }
            detail={
              isInitialLoading
                ? "Probing FastAPI liveness endpoint."
                : snapshot?.backendStatus === "healthy"
                  ? `Process responding (${snapshot.version ? `v${snapshot.version}` : "live"}).`
                  : "Unable to reach the Sentinel FastAPI service."
            }
          />

          <StatusCard
            title="PostgreSQL Status"
            state={databaseState}
            badgeText={
              isInitialLoading
                ? "Loading"
                : snapshot?.databaseStatus === "healthy"
                  ? "Healthy"
                  : snapshot?.databaseStatus === "unavailable"
                    ? "Unavailable"
                    : "Unknown"
            }
            primaryValue={
              isInitialLoading
                ? "Checking DB..."
                : snapshot?.databaseStatus === "healthy"
                  ? "Connected"
                  : snapshot?.databaseStatus === "unavailable"
                    ? "Unavailable"
                    : "Unknown"
            }
            detail={
              isInitialLoading
                ? "Waiting for readiness probe."
                : snapshot?.databaseStatus === "healthy"
                  ? `SELECT 1 succeeded in ${snapshot.databaseDurationMs?.toFixed(2) ?? "—"} ms.`
                  : snapshot?.databaseStatus === "unavailable"
                    ? "Backend reported PostgreSQL connectivity failure."
                    : "Database state unknown while backend is unreachable."
            }
          />

          <StatusCard
            title="Overall Readiness"
            state={readinessState}
            badgeText={
              isInitialLoading
                ? "Loading"
                : snapshot?.overallReadiness === "ready"
                  ? "Ready"
                  : snapshot?.overallReadiness === "degraded"
                    ? "Not Ready"
                    : "Unknown"
            }
            primaryValue={
              isInitialLoading
                ? "Evaluating..."
                : snapshot?.overallReadiness === "ready"
                  ? "System Ready"
                  : snapshot?.overallReadiness === "degraded"
                    ? "Degraded"
                    : "Backend unreachable"
            }
            detail={
              isInitialLoading
                ? "Running live and readiness checks."
                : snapshot?.overallReadiness === "ready"
                  ? "All platform dependencies are healthy."
                  : snapshot?.overallReadiness === "degraded"
                    ? "Backend is running, but database readiness failed."
                    : "Cannot verify readiness because backend is unreachable."
            }
          />
        </div>
      </section>

      {overview && (
        <section aria-labelledby="monitoring-summary-heading">
          <div className="section-header">
            <h2 id="monitoring-summary-heading" className="section-title">
              Monitoring &amp; Incident Summary
            </h2>
            <span className="auto-refresh-note">
              Last collection:{" "}
              {overview.collector.last_success_at
                ? new Date(overview.collector.last_success_at).toLocaleTimeString()
                : "never"}
            </span>
          </div>

          <div className="overview-grid">
            <StatusCard
              title="Monitoring Collector"
              state={
                collectorHealthy
                  ? "healthy"
                  : collectorStale
                    ? "unknown"
                    : overview.collector.running
                      ? "unknown"
                      : "unavailable"
              }
              badgeText={
                collectorHealthy
                  ? "Healthy"
                  : collectorStale
                    ? "Unknown"
                    : overview.collector.running
                      ? "Degraded"
                      : "Unavailable"
              }
              primaryValue={
                collectorHealthy
                  ? "Collecting"
                  : collectorStale
                    ? "Stale"
                    : overview.collector.running
                      ? "Retrying"
                      : "Stopped"
              }
              detail={
                overview.collector.last_error
                  ? `Last error: ${overview.collector.last_error}`
                  : `Cycle duration: ${overview.collector.last_cycle_duration_ms?.toFixed(1) ?? "—"} ms`
              }
            />

            <StatusCard
              title="Demo Shop (Observed)"
              state={mapDemoShopStateToCardHealth(
                collectorStale ? "unknown" : overview.demo_shop_status,
                false,
              )}
              badgeText={
                collectorStale
                  ? "Unknown"
                  : labelForHealth(overview.demo_shop_status)
              }
              primaryValue={
                collectorStale
                  ? "Unknown"
                  : labelForHealth(overview.demo_shop_status)
              }
              detail={`product_api: ${labelForHealth(overview.components.product_api)} · payment_api: ${labelForHealth(overview.components.payment_api)} · database: ${labelForHealth(overview.components.database)}`}
            />

            <StatusCard
              title="Active Incidents"
              state={
                overview.active_incidents.total > 0 ? "unavailable" : "healthy"
              }
              badgeText={
                overview.active_incidents.total > 0 ? "Active" : "Clear"
              }
              primaryValue={`${overview.active_incidents.total} Active`}
              detail={`CRITICAL: ${overview.active_incidents.by_severity.CRITICAL ?? 0} · HIGH: ${overview.active_incidents.by_severity.HIGH ?? 0} · MEDIUM: ${overview.active_incidents.by_severity.MEDIUM ?? 0} · LOW: ${overview.active_incidents.by_severity.LOW ?? 0}`}
            />
          </div>

          <div className="monitor-panel" style={{ marginTop: "1rem" }}>
            <div className="monitor-row">
              <span className="monitor-label">Product API Error Rate / p95</span>
              <span className="monitor-endpoint">
                {formatMetricSummary(
                  prodErrorMetric,
                  (v) => `${(v * 100).toFixed(1)}% error rate`,
                )}
              </span>
              <span className="monitor-metric">
                {formatMetricSummary(
                  prodLatencyMetric,
                  (v) => `p95: ${v.toFixed(3)} s`,
                )}
              </span>
            </div>
            <div className="monitor-row">
              <span className="monitor-label">Payment API Error Rate / p95</span>
              <span className="monitor-endpoint">
                {formatMetricSummary(
                  payErrorMetric,
                  (v) => `${(v * 100).toFixed(1)}% error rate`,
                )}
              </span>
              <span className="monitor-metric">
                {formatMetricSummary(
                  payLatencyMetric,
                  (v) => `p95: ${v.toFixed(3)} s`,
                )}
              </span>
            </div>
            <div className="monitor-row">
              <span className="monitor-label">Database Latency</span>
              <span className="monitor-endpoint">
                {formatMetricSummary(
                  dbQueryMetric,
                  (v) => `Query p95: ${v.toFixed(3)} s`,
                )}
              </span>
              <span className="monitor-metric">
                {formatMetricSummary(
                  dbProbeMetric,
                  (v) => `Health probe: ${v.toFixed(2)} ms`,
                )}
              </span>
            </div>
          </div>

          <div style={{ marginTop: "1rem" }}>
            <div className="section-header">
              <h3 className="section-title">Recent Incidents</h3>
              <Link className="nav-link" to="/incidents">
                View All Incidents
              </Link>
            </div>
            {overview.recent_incidents.length === 0 ? (
              <div className="empty-panel">No incidents recorded yet.</div>
            ) : (
              <div className="monitor-panel">
                {overview.recent_incidents.map((inc) => (
                  <div key={inc.id} className="monitor-row">
                    <span className="monitor-label">
                      [{inc.severity}] {inc.rule_id} · {inc.status}
                    </span>
                    <Link
                      to={`/incidents/${inc.id}`}
                      className="monitor-endpoint"
                      style={{ textDecoration: "underline" }}
                    >
                      {inc.title} ({inc.affected_service})
                    </Link>
                    <span className="monitor-metric">
                      {new Date(inc.started_at).toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      <section aria-labelledby="service-status-heading">
        <div className="section-header">
          <h2 id="service-status-heading" className="section-title">
            Demo Shop Service Status
          </h2>
          <span className="auto-refresh-note">
            Target: {demoShopSnapshot?.apiBaseUrl ?? "VITE_DEMO_SHOP_API_URL"}
          </span>
        </div>

        {!demoShopReachable && demoShopSnapshot?.errorMessage && (
          <div className="alert-banner" role="status" style={{ marginBottom: "1rem" }}>
            <div>
              <strong>Demo Shop Unreachable</strong>
              <span>{demoShopSnapshot.errorMessage}</span>
            </div>
          </div>
        )}

        <div className="overview-grid">
          <StatusCard
            title="Product API"
            state={mapDemoShopStateToCardHealth(
              demoShopSnapshot?.productApiStatus,
              demoShopInitialLoading,
            )}
            badgeText={
              demoShopInitialLoading
                ? "Loading"
                : !demoShopReachable
                  ? "Unreachable"
                  : demoShopSnapshot?.productApiStatus === "ok"
                    ? "Healthy"
                    : "Unavailable"
            }
            primaryValue={
              demoShopInitialLoading
                ? "Checking..."
                : !demoShopReachable
                  ? "unreachable"
                  : demoShopSnapshot?.productApiStatus === "ok"
                    ? "Operational"
                    : "Unavailable"
            }
            detail={
              !demoShopReachable
                ? "Demo Shop service could not be reached."
                : "Catalog and inventory endpoint group (/api/v1/products)."
            }
          />

          <StatusCard
            title="Payment API"
            state={mapDemoShopStateToCardHealth(
              demoShopSnapshot?.paymentApiStatus,
              demoShopInitialLoading,
            )}
            badgeText={
              demoShopInitialLoading
                ? "Loading"
                : !demoShopReachable
                  ? "Unreachable"
                  : demoShopSnapshot?.paymentApiStatus === "ok"
                    ? "Healthy"
                    : "Unavailable"
            }
            primaryValue={
              demoShopInitialLoading
                ? "Checking..."
                : !demoShopReachable
                  ? "unreachable"
                  : demoShopSnapshot?.paymentApiStatus === "ok"
                    ? "Operational"
                    : "Unavailable"
            }
            detail={
              !demoShopReachable
                ? "Demo Shop service could not be reached."
                : "Checkout and order transaction group (/api/v1/checkout)."
            }
          />

          <StatusCard
            title="Demo Database"
            state={mapDemoShopStateToCardHealth(
              demoShopSnapshot?.databaseStatus,
              demoShopInitialLoading,
            )}
            badgeText={
              demoShopInitialLoading
                ? "Loading"
                : !demoShopReachable
                  ? "Unknown"
                  : demoShopSnapshot?.databaseStatus === "ok"
                    ? "Healthy"
                    : demoShopSnapshot?.databaseStatus === "degraded"
                      ? "Degraded"
                      : "Unavailable"
            }
            primaryValue={
              demoShopInitialLoading
                ? "Checking..."
                : !demoShopReachable
                  ? "unknown"
                  : demoShopSnapshot?.databaseStatus === "ok"
                    ? "Connected"
                    : demoShopSnapshot?.databaseStatus === "degraded"
                      ? "Degraded"
                      : "Unavailable"
            }
            detail={
              !demoShopReachable
                ? "Database status unknown while Demo Shop is unreachable."
                : demoShopSnapshot?.databaseLatencyMs !== null &&
                    demoShopSnapshot?.databaseLatencyMs !== undefined
                  ? `SELECT 1 latency: ${demoShopSnapshot.databaseLatencyMs.toFixed(2)} ms`
                  : "Demo database health check failed."
            }
          />
        </div>
      </section>

      <ConnectionMonitor snapshot={snapshot} isLoading={isLoading} />
    </main>
  );
}
