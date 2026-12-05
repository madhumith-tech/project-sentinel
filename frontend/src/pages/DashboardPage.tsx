import { useCallback, useEffect, useState } from "react";
import { ConnectionMonitor } from "../components/ConnectionMonitor";
import { StatusCard } from "../components/StatusCard";
import { fetchDemoShopHealth } from "../services/demoShopApi";
import { fetchSystemSnapshot } from "../services/healthApi";
import type { DemoShopStatusSnapshot } from "../types/demoShop";
import type { ComponentHealth, SystemSnapshot } from "../types/health";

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
  if (state === "ok") {
    return "healthy";
  }
  if (state === "degraded" || state === "unknown" || state === "unreachable") {
    return state === "degraded" ? "unknown" : "unknown";
  }
  return "unavailable";
}

export function DashboardPage({ onHeaderMetaUpdate }: DashboardPageProps) {
  const [snapshot, setSnapshot] = useState<SystemSnapshot | null>(null);
  const [demoShopSnapshot, setDemoShopSnapshot] =
    useState<DemoShopStatusSnapshot | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const loadHealth = useCallback(async () => {
    setIsLoading(true);
    try {
      const [sentinelResult, demoShopResult] = await Promise.all([
        fetchSystemSnapshot(),
        fetchDemoShopHealth(),
      ]);
      setSnapshot(sentinelResult);
      setDemoShopSnapshot(demoShopResult);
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
                  ? "All Phase 0 platform dependencies are healthy."
                  : snapshot?.overallReadiness === "degraded"
                    ? "Backend is running, but database readiness failed."
                    : "Cannot verify readiness because backend is unreachable."
            }
          />
        </div>
      </section>

      <section aria-labelledby="service-status-heading">
        <div className="section-header">
          <h2 id="service-status-heading" className="section-title">
            Demo Shop Service Status
          </h2>
          <span className="auto-refresh-note">
            Target: {demoShopSnapshot?.apiBaseUrl ?? "VITE_DEMO_SHOP_API_URL"}
          </span>
        </div>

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
