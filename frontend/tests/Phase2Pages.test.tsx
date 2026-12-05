import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App, { createAppQueryClient } from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildOverviewPayload(overrides?: {
  stale?: boolean;
  demoShopStatus?: "healthy" | "degraded" | "unavailable" | "unknown";
  noTraffic?: boolean;
}) {
  const now = "2026-12-05T12:00:00Z";
  return {
    server_time: now,
    collector: {
      monitoring_enabled: true,
      running: true,
      stale: overrides?.stale ?? false,
      stale_since: overrides?.stale ? "2026-12-05T11:59:45Z" : null,
      last_attempt_at: now,
      last_success_at: overrides?.stale ? "2026-12-05T11:59:30Z" : now,
      consecutive_failures: overrides?.stale ? 3 : 0,
      last_error: overrides?.stale ? "timeout" : null,
      last_cycle_duration_ms: 18.4,
    },
    demo_shop_status: overrides?.demoShopStatus ?? "healthy",
    components: {
      product_api: overrides?.demoShopStatus ?? "healthy",
      payment_api: overrides?.demoShopStatus ?? "healthy",
      database: overrides?.demoShopStatus ?? "healthy",
    },
    latest_metrics: [
      {
        metric_name: "http_error_rate",
        labels: { service: "product-api" },
        value: overrides?.noTraffic ? null : 0.0,
        reason: overrides?.noTraffic ? "no_recent_traffic" : null,
        collected_at: now,
      },
      {
        metric_name: "http_latency_p95_seconds",
        labels: { service: "product-api" },
        value: overrides?.noTraffic ? null : 0.045,
        reason: overrides?.noTraffic ? "no_recent_traffic" : null,
        collected_at: now,
      },
      {
        metric_name: "db_health_latency_ms",
        labels: {},
        value: 3.5,
        reason: null,
        collected_at: now,
      },
    ],
    active_incidents: {
      total: 1,
      by_severity: { CRITICAL: 0, HIGH: 1, MEDIUM: 0, LOW: 0 },
    },
    recent_incidents: [
      {
        id: 1,
        incident_key: "D002:product-api:product_api",
        rule_id: "D002",
        title: "High HTTP 5xx error rate on product-api",
        severity: "HIGH",
        status: "OPEN",
        affected_service: "product-api",
        affected_component: "product_api",
        started_at: now,
        last_observed_at: now,
        resolved_at: null,
        peak_value: 0.5,
      },
    ],
  };
}

describe("Phase 2 Overview, Metrics, Incidents, and Incident Detail", () => {
  it("renders Overview in healthy, stale, degraded, and no-traffic states", async () => {
    window.history.pushState({}, "", "/");
    let currentOverview = buildOverviewPayload({ noTraffic: true });

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/monitoring/overview")) {
        return Promise.resolve(jsonResponse(currentOverview));
      }
      if (url.includes(":8000/api/v1/health/live")) {
        return Promise.resolve(
          jsonResponse({
            status: "ok",
            service: "Project Sentinel",
            version: "0.1.0",
            environment: "demo",
            timestamp: "2026-12-05T12:00:00Z",
          }),
        );
      }
      if (url.includes(":8000/api/v1/health/ready")) {
        return Promise.resolve(
          jsonResponse({
            status: "ready",
            database: { status: "healthy", duration_ms: 1.5 },
            timestamp: "2026-12-05T12:00:00Z",
          }),
        );
      }
      if (url.includes(":8001/api/v1/health")) {
        return Promise.resolve(
          jsonResponse({
            status: "ok",
            service: "Demo Shop",
            version: "0.1.0",
            environment: "demo",
            components: {
              product_api: { status: "ok" },
              payment_api: { status: "ok" },
              database: { status: "ok", latency_ms: 2.5 },
            },
            timestamp: "2026-12-05T12:00:00Z",
          }),
        );
      }
      return Promise.resolve(
        jsonResponse({
          name: "Project Sentinel",
          description: "Monitoring",
          version: "0.1.0",
          environment: "demo",
        }),
      );
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("Monitoring & Incident Summary")).toBeInTheDocument();
    });
    expect(
      screen.getAllByText(
        "No recent traffic — latency and error rate cannot be measured",
      ).length,
    ).toBeGreaterThan(0);

    // Switch to stale state
    currentOverview = buildOverviewPayload({ stale: true, demoShopStatus: "unknown" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => {
      expect(screen.getByText(/monitoring data stale since/)).toBeInTheDocument();
    });

    // Switch to degraded state
    currentOverview = buildOverviewPayload({ demoShopStatus: "degraded" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => {
      expect(screen.getAllByText("Degraded").length).toBeGreaterThan(0);
    });
  });

  it("renders Incidents list with filters and Incident Detail with evidence and acknowledge", async () => {
    window.history.pushState({}, "", "/incidents");
    let acked = false;

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.includes("/api/v1/incidents/1/acknowledge") && method === "POST") {
        acked = true;
        return Promise.resolve(
          jsonResponse({
            id: 1,
            incident_key: "D002:product-api:product_api",
            rule_id: "D002",
            title: "High HTTP 5xx error rate on product-api",
            description: "Error rate exceeded 20%.",
            severity: "HIGH",
            status: "ACKNOWLEDGED",
            affected_service: "product-api",
            affected_component: "product_api",
            started_at: "2026-12-05T12:00:00Z",
            last_observed_at: "2026-12-05T12:00:15Z",
            resolved_at: null,
            acknowledged_at: "2026-12-05T12:00:20Z",
            acknowledged_by: "operator",
            peak_value: 0.5,
            peak_at: "2026-12-05T12:00:15Z",
            created_at: "2026-12-05T12:00:15Z",
            updated_at: "2026-12-05T12:00:20Z",
          }),
        );
      }
      if (url.includes("/api/v1/incidents/1/timeline")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 1,
            events: [
              {
                id: 1,
                incident_id: 1,
                event_type: "DETECTED",
                message: "Incident detected by D002.",
                details: {},
                occurred_at: "2026-12-05T12:00:15Z",
              },
            ],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/1/evidence")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 1,
            items: [
              {
                id: 1,
                incident_id: 1,
                evidence_ref: "EV-001",
                kind: "METRIC_WINDOW",
                captured_at: "2026-12-05T12:00:15Z",
                summary: "http_error_rate observed=0.5 vs threshold=0.2",
                data: { observed_value: 0.5, threshold: 0.2 },
                is_current: true,
              },
            ],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/1")) {
        return Promise.resolve(
          jsonResponse({
            id: 1,
            incident_key: "D002:product-api:product_api",
            rule_id: "D002",
            title: "High HTTP 5xx error rate on product-api",
            description: "Error rate exceeded 20%.",
            severity: "HIGH",
            status: acked ? "ACKNOWLEDGED" : "OPEN",
            affected_service: "product-api",
            affected_component: "product_api",
            started_at: "2026-12-05T12:00:00Z",
            last_observed_at: "2026-12-05T12:00:15Z",
            resolved_at: null,
            acknowledged_at: acked ? "2026-12-05T12:00:20Z" : null,
            acknowledged_by: acked ? "operator" : null,
            peak_value: 0.5,
            peak_at: "2026-12-05T12:00:15Z",
            created_at: "2026-12-05T12:00:15Z",
            updated_at: "2026-12-05T12:00:15Z",
          }),
        );
      }
      if (url.includes("/api/v1/incidents")) {
        return Promise.resolve(
          jsonResponse({
            total: 1,
            limit: 20,
            offset: 0,
            items: [
              {
                id: 1,
                incident_key: "D002:product-api:product_api",
                rule_id: "D002",
                title: "High HTTP 5xx error rate on product-api",
                description: "Error rate exceeded 20%.",
                severity: "HIGH",
                status: "OPEN",
                affected_service: "product-api",
                affected_component: "product_api",
                started_at: "2026-12-05T12:00:00Z",
                last_observed_at: "2026-12-05T12:00:15Z",
                resolved_at: null,
                acknowledged_at: null,
                acknowledged_by: null,
                peak_value: 0.5,
                peak_at: "2026-12-05T12:00:15Z",
                created_at: "2026-12-05T12:00:15Z",
                updated_at: "2026-12-05T12:00:15Z",
              },
            ],
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByText("High HTTP 5xx error rate on product-api"),
      ).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Severity"), {
      target: { value: "HIGH" },
    });

    await waitFor(() => {
      expect(
        screen.getByRole("link", {
          name: "High HTTP 5xx error rate on product-api",
        }),
      ).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole("link", {
        name: "High HTTP 5xx error rate on product-api",
      }),
    );

    await waitFor(() => {
      expect(screen.getByText("EV-001")).toBeInTheDocument();
    });
    expect(screen.getByText("current")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Acknowledged" })).toBeDisabled();
    });
  });

  it("renders Metrics page loading, empty, error states and polls once per interval", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.pushState({}, "", "/metrics");

    let mode: "empty" | "error" = "empty";
    let historyCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/monitoring/config")) {
        return Promise.resolve(
          jsonResponse({
            monitoring_enabled: true,
            monitoring_interval_seconds: 5,
            monitoring_request_timeout_seconds: 3,
            rate_window_seconds: 30,
            rate_min_requests: 5,
            metric_retention_hours: 6,
            detection_min_samples: 3,
            detection_sustain_seconds: 15,
            detection_unavailable_sustain_seconds: 10,
            recovery_confirm_seconds: 30,
            error_rate_threshold: 0.2,
            latency_p95_threshold_seconds: 1.0,
            db_latency_threshold_seconds: 0.5,
            db_latency_threshold_ms: 500,
          }),
        );
      }
      if (url.includes("/api/v1/monitoring/metrics/history")) {
        historyCalls += 1;
        if (mode === "error") {
          return Promise.resolve(jsonResponse({ detail: "Backend error" }, 500));
        }
        return Promise.resolve(
          jsonResponse({
            metric: "http_request_rate",
            service: null,
            component: null,
            from_time: "2026-12-05T11:45:00Z",
            to_time: "2026-12-05T12:00:00Z",
            bucket_seconds: 5,
            points: [],
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({
      defaultOptions: {
        queries: { retry: false, refetchOnWindowFocus: false },
      },
    });
    render(<App queryClient={qc} />);

    expect(screen.getByText("Loading metric history...")).toBeInTheDocument();

    await waitFor(() => {
      expect(
        screen.getByText("No metric samples found for the selected 15m window."),
      ).toBeInTheDocument();
    });
    const initialCalls = historyCalls; // 9 series in initial batch
    expect(initialCalls).toBe(9);

    // Advance 5s -> exactly one more polling batch (9 more calls)
    mode = "error";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5050);
    });

    await waitFor(() => {
      expect(screen.getByText("Failed to Load Metrics")).toBeInTheDocument();
    });
    expect(historyCalls).toBe(18);
    vi.useRealTimers();
  });
});
