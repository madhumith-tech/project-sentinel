import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Phase 6 IntelligencePage & SimilarIncidentsPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders IntelligencePage tables, separate effectiveness rates, and insight acknowledgement", async () => {
    window.history.pushState({}, "", "/intelligence");
    let acked = false;

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.includes("/api/v1/intelligence/overview")) {
        return Promise.resolve(
          jsonResponse({
            total_incidents: 4,
            active_incidents: 1,
            recurring_patterns: 1,
            active_insights: acked ? 0 : 1,
            active_warnings: acked ? 0 : 1,
            total_executions: 3,
            verified_executions: 2,
            finished_verifications: 2,
            overall_verified_rate: 1.0,
            metric_retention_hours: 6,
            recurrence_window_hours: 24,
            warning_evaluations: [
              {
                service: "product-api",
                metric: "http_latency_p95_seconds",
                status: "warning",
                level: "MODERATE",
                recent_value: 0.65,
                baseline_value: 0.12,
                incident_threshold: 1.0,
                recent_samples: 8,
                baseline_samples: 12,
                recent_window_minutes: 5,
                baseline_window_minutes: 20,
                explanation: "Sustained statistical rise in latency below 1.0s threshold.",
                suggested_operator_check: "Inspect product-api slow routes.",
              },
              {
                service: "payment-api",
                metric: "http_error_rate",
                status: "insufficient data",
                level: null,
                recent_value: null,
                baseline_value: null,
                incident_threshold: 0.2,
                recent_samples: 2,
                baseline_samples: 3,
                recent_window_minutes: 5,
                baseline_window_minutes: 20,
                explanation: "insufficient data: need >= 6 non-NULL samples",
                suggested_operator_check: null,
              },
            ],
          }),
        );
      }

      if (url.includes("/api/v1/intelligence/insights/10/acknowledge") && method === "POST") {
        acked = true;
        return Promise.resolve(
          jsonResponse({
            id: 10,
            type: "EARLY_WARNING",
            service: "product-api",
            incident_id: null,
            level: "MODERATE",
            evidence: {},
            explanation: "Sustained latency rise",
            status: "ACKNOWLEDGED",
            dedup_key: "early_warning:product-api:http_latency_p95_seconds",
            actor: "operator",
            decided_at: "2026-12-05T16:00:00Z",
            created_at: "2026-12-05T15:59:00Z",
            updated_at: "2026-12-05T16:00:00Z",
            expires_at: "2026-12-05T16:30:00Z",
          }),
        );
      }

      if (url.includes("/api/v1/intelligence/insights")) {
        return Promise.resolve(
          jsonResponse({
            total: 1,
            items: [
              {
                id: 10,
                type: "EARLY_WARNING",
                service: "product-api",
                incident_id: null,
                level: "MODERATE",
                evidence: {},
                explanation: "Sustained latency rise",
                status: acked ? "ACKNOWLEDGED" : "ACTIVE",
                dedup_key: "early_warning:product-api:http_latency_p95_seconds",
                actor: acked ? "operator" : null,
                decided_at: acked ? "2026-12-05T16:00:00Z" : null,
                created_at: "2026-12-05T15:59:00Z",
                updated_at: "2026-12-05T15:59:00Z",
                expires_at: "2026-12-05T16:30:00Z",
              },
            ],
          }),
        );
      }

      if (url.includes("/api/v1/intelligence/recovery-effectiveness")) {
        return Promise.resolve(
          jsonResponse({
            total_executions: 3,
            items: [
              {
                action: "START_SERVICE",
                service: "demo-shop",
                executed: 2,
                execution_succeeded: 2,
                execution_success_rate: 1.0,
                verified: 2,
                failed: 0,
                inconclusive_or_timed_out: 0,
                pending: 0,
                finished_verifications: 2,
                verified_rate: 1.0,
                data_label: "limited data",
                avg_resolution_seconds: 80.5,
              },
              {
                action: "RESTART_SERVICE",
                service: "product-api",
                executed: 1,
                execution_succeeded: 1,
                execution_success_rate: 1.0,
                verified: 0,
                failed: 0,
                inconclusive_or_timed_out: 0,
                pending: 1,
                finished_verifications: 0,
                verified_rate: null,
                data_label: "no data",
                avg_resolution_seconds: null,
              },
            ],
          }),
        );
      }

      if (url.includes("/api/v1/intelligence/services")) {
        return Promise.resolve(
          jsonResponse({
            recurrence_window_hours: 24,
            items: [
              {
                service: "demo-shop",
                incident_count: 3,
                recurrences: 2,
                most_common_rule: "D001",
                verified: 2,
                finished_verifications: 2,
                verified_rate: 1.0,
                data_label: "limited data",
                avg_resolution_seconds: 78.0,
                median_resolution_seconds: 76.0,
                risk_level: "HIGH",
                risk_reasons: ["2 recurring incident repeat(s) within 24h."],
              },
            ],
          }),
        );
      }

      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByText("Incident Intelligence & Early Warnings"),
      ).toBeInTheDocument();
    });

    expect(screen.getByText("START_SERVICE")).toBeInTheDocument();
    expect(screen.getByText("RESTART_SERVICE")).toBeInTheDocument();
    expect(screen.getByText("insufficient data")).toBeInTheDocument();
    expect(screen.getByText("no data")).toBeInTheDocument();
    expect(screen.getAllByText("limited data").length).toBeGreaterThanOrEqual(2);

    fireEvent.change(screen.getByLabelText("Insight Operator Token"), {
      target: { value: "op-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));

    await waitFor(() => {
      expect(screen.getByText("ACKNOWLEDGED")).toBeInTheDocument();
    });
  });

  it("renders empty and error states on IntelligencePage", async () => {
    window.history.pushState({}, "", "/intelligence");

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/intelligence/overview")) {
        return Promise.resolve(jsonResponse({ detail: "Backend error" }, 500));
      }
      if (url.includes("/api/v1/intelligence/insights")) {
        return Promise.resolve(jsonResponse({ total: 0, items: [] }));
      }
      if (url.includes("/api/v1/intelligence/recovery-effectiveness")) {
        return Promise.resolve(jsonResponse({ total_executions: 0, items: [] }));
      }
      if (url.includes("/api/v1/intelligence/services")) {
        return Promise.resolve(jsonResponse({ recurrence_window_hours: 24, items: [] }));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByText("Intelligence Overview Unavailable"),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(/No persisted warnings or recurrence insights recorded yet/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No recovery executions recorded yet/i),
    ).toBeInTheDocument();
  });

  it("renders SimilarPastIncidents panel on IncidentDetailPage", async () => {
    window.history.pushState({}, "", "/incidents/30");
    const now = "2026-12-05T16:00:00Z";

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/intelligence/incidents/30/similar")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 30,
            rule_id: "D001",
            affected_service: "demo-shop",
            is_recurring: true,
            recurrence_count: 2,
            recurrence_window_hours: 24,
            similar_incidents: [
              {
                incident_id: 16,
                title: "Demo Shop unreachable earlier",
                rule_id: "D001",
                affected_service: "demo-shop",
                affected_component: "demo-shop",
                status: "RESOLVED",
                started_at: "2026-12-05T14:00:00Z",
                score: 0.9,
                matching_factors: ["same rule (D001: +0.45)", "same service (demo-shop: +0.30)"],
                recovery_action: "START_SERVICE",
                execution_status: "SUCCEEDED",
                verification_status: "VERIFIED",
                resolution_seconds: 76.0,
              },
            ],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/30/investigations")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/30/recovery-plans")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/30/verification")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 30,
            execution_id: null,
            execution_status: null,
            execution_action: null,
            execution_target: null,
            execution_verification_status: null,
            max_runs: 3,
            can_retry: false,
            retry_disabled_reason: null,
            latest: null,
            history: [],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/30/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 30, events: [] }));
      }
      if (url.includes("/api/v1/incidents/30/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 30, items: [] }));
      }
      if (url.includes("/api/v1/incidents/30")) {
        return Promise.resolve(
          jsonResponse({
            id: 30,
            incident_key: "D001:demo-shop:demo-shop",
            rule_id: "D001",
            title: "Demo Shop unreachable",
            description: "Unreachable",
            severity: "CRITICAL",
            status: "OPEN",
            affected_service: "demo-shop",
            affected_component: "demo-shop",
            started_at: now,
            last_observed_at: now,
            resolved_at: null,
            acknowledged_at: null,
            acknowledged_by: null,
            peak_value: 0.0,
            peak_at: now,
            created_at: now,
            updated_at: now,
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("Similar Past Incidents")).toBeInTheDocument();
      expect(screen.getByText("Recurring (2 in 24h)")).toBeInTheDocument();
      expect(screen.getByText("#16 · Demo Shop unreachable earlier")).toBeInTheDocument();
      expect(screen.getByText("90%")).toBeInTheDocument();
    });
  });

  it("renders fallback page for unknown routes and rejects invalid incident IDs cleanly", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({}));

    window.history.pushState({}, "", "/nonexistent-route");
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(<App queryClient={qc1} />);
    await waitFor(() => {
      expect(screen.getByText(/Page Not Found/i)).toBeInTheDocument();
    });
    unmount();

    window.history.pushState({}, "", "/incidents/invalid");
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<App queryClient={qc2} />);
    await waitFor(() => {
      expect(screen.getByText("Invalid Incident ID")).toBeInTheDocument();
    });
  });
});
