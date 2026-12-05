import { useCallback, useEffect, useState } from "react";
import { ConnectionMonitor } from "../components/ConnectionMonitor";
import { Header } from "../components/Header";
import { StatusCard } from "../components/StatusCard";
import { fetchSystemSnapshot } from "../services/healthApi";
import type { ComponentHealth, SystemSnapshot } from "../types/health";

const AUTO_REFRESH_INTERVAL_MS = 10_000;

export function DashboardPage() {
  const [snapshot, setSnapshot] = useState<SystemSnapshot | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const loadHealth = useCallback(async () => {
    setIsLoading(true);
    try {
      const result = await fetchSystemSnapshot();
      setSnapshot(result);
    } finally {
      setIsLoading(false);
    }
  }, []);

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

  return (
    <div className="app-shell">
      <Header
        appName={snapshot?.appName ?? null}
        version={snapshot?.version ?? null}
        environment={snapshot?.environment ?? null}
        isLoading={isLoading}
      />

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

        <ConnectionMonitor snapshot={snapshot} isLoading={isLoading} />
      </main>
    </div>
  );
}
