import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { createAppQueryClient } from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildIncidentDetail(id = 7) {
  const now = "2026-12-05T12:00:00Z";
  return {
    id,
    incident_key: "D004:database:database",
    rule_id: "D004",
    title: "Database query latency elevated",
    description: "Database p95 latency exceeded 0.5s.",
    severity: "CRITICAL",
    status: "OPEN",
    affected_service: "database",
    affected_component: "database",
    started_at: now,
    last_observed_at: now,
    resolved_at: null,
    acknowledged_at: null,
    acknowledged_by: null,
    peak_value: 2.8,
    peak_at: now,
    created_at: now,
    updated_at: now,
  };
}

const SAMPLE_AI_REPORT = {
  summary: "Database latency increased steeply compared to the baseline window.",
  assessment: {
    what_happened: "Database p95 rose above 2.5s.",
    affected_service: "database",
    affected_component: "database",
    impact: "Checkout and product operations slowed down.",
    evidence_quality: "GOOD",
  },
  hypotheses: [
    {
      description: "Database lock contention or slow query bottleneck.",
      confidence: "HIGH",
      supporting_refs: ["INV-EV-001"],
      contradicting_refs: [],
      explanation: "Post-start p95 latency jumped while error rate stayed nominal.",
      how_to_verify: "Inspect slow queries and pg_stat_activity locks.",
    },
  ],
  alternative_explanations: ["Connection pool exhaustion under spike load."],
  missing_evidence: ["pg_stat_activity snapshot not collected."],
  recommended_actions: [
    {
      description: "Restart overloaded DB worker pool after review.",
      type: "MITIGATE",
      risk_level: "MEDIUM",
      requires_approval: true,
      verification_steps: ["Confirm db_query_latency_p95_seconds returns below 0.5s."],
    },
  ],
  overall_confidence: "HIGH",
};

describe("Phase 3 AI Investigation on Incident Detail Page", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("triggers manual investigation, polls active QUEUED state, and inspects cited evidence", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.pushState({}, "", "/incidents/7");

    let stage: "empty" | "queued" | "completed" = "empty";

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.includes("/api/v1/ai/status")) {
        return Promise.resolve(
          jsonResponse({
            enabled: true,
            configured: true,
            provider: "adaption",
            model: "adaption/test-model",
            auto_investigate: true,
            auto_investigate_delay_seconds: 20,
            active_investigations: stage === "queued" ? 1 : 0,
            last_success_at: null,
            last_error_at: null,
            last_error_message: null,
          }),
        );
      }

      if (url.includes("/api/v1/incidents/7/investigate") && method === "POST") {
        stage = "queued";
        return Promise.resolve(
          jsonResponse(
            {
              id: 11,
              incident_id: 7,
              provider: "adaption",
              model: "adaption/test-model",
              status: "QUEUED",
              trigger_type: "MANUAL",
              report: null,
              error_code: null,
              error_message: null,
              created_at: "2026-12-05T12:00:25Z",
              started_at: null,
              completed_at: null,
              duration_ms: null,
            },
            202,
          ),
        );
      }

      if (url.includes("/api/v1/incidents/7/investigations")) {
        if (stage === "empty") {
          return Promise.resolve(jsonResponse([]));
        }
        if (stage === "queued") {
          return Promise.resolve(
            jsonResponse([
              {
                id: 11,
                incident_id: 7,
                provider: "adaption",
                model: "adaption/test-model",
                status: "QUEUED",
                trigger_type: "MANUAL",
                report: null,
                error_code: null,
                error_message: null,
                created_at: "2026-12-05T12:00:25Z",
                started_at: null,
                completed_at: null,
                duration_ms: null,
              },
            ]),
          );
        }
        return Promise.resolve(
          jsonResponse([
            {
              id: 11,
              incident_id: 7,
              provider: "adaption",
              model: "adaption/test-model",
              status: "COMPLETED",
              trigger_type: "MANUAL",
              report: SAMPLE_AI_REPORT,
              error_code: null,
              error_message: null,
              created_at: "2026-12-05T12:00:25Z",
              started_at: "2026-12-05T12:00:26Z",
              completed_at: "2026-12-05T12:00:28Z",
              duration_ms: 1420.5,
            },
          ]),
        );
      }

      if (url.includes("/api/v1/investigations/11/evidence")) {
        return Promise.resolve(
          jsonResponse({
            investigation_id: 11,
            items: [
              {
                id: 101,
                investigation_id: 11,
                ref: "INV-EV-001",
                evidence_type: "METRIC_STATS",
                source: "sentinel.metric_samples",
                observed_at: "2026-12-05T12:00:25Z",
                summary: "Database latency jumped from 0.04s baseline to 2.8s.",
                data: { db_query_latency_p95_seconds: 2.8 },
              },
            ],
          }),
        );
      }

      if (url.includes("/api/v1/incidents/7/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 7, events: [] }));
      }
      if (url.includes("/api/v1/incidents/7/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 7, items: [] }));
      }
      if (url.includes("/api/v1/incidents/7")) {
        return Promise.resolve(jsonResponse(buildIncidentDetail(7)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByText(/No investigation has run for this incident yet/i),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText("AI-generated hypothesis, not a confirmed root cause"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Investigate" }));

    await waitFor(() => {
      expect(
        screen.getByText(/Investigation #11 is queued/i),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "QUEUED..." })).toBeDisabled();

    stage = "completed";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });

    await waitFor(() => {
      expect(
        screen.getByText(
          "Database latency increased steeply compared to the baseline window.",
        ),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("Requires Approval")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Re-investigate" }),
    ).toBeEnabled();

    fireEvent.click(
      screen.getByRole("button", { name: "Supporting: INV-EV-001" }),
    );
    await waitFor(() => {
      expect(
        screen.getByText(/"db_query_latency_p95_seconds": 2.8/),
      ).toBeInTheDocument();
    });
  });

  it("renders Local fallback badge and FAILED error state clearly", async () => {
    window.history.pushState({}, "", "/incidents/8");

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/ai/status")) {
        return Promise.resolve(
          jsonResponse({
            enabled: false,
            configured: false,
            provider: "local_fallback",
            model: "deterministic-summary-v1",
            auto_investigate: true,
            auto_investigate_delay_seconds: 20,
            active_investigations: 0,
            last_success_at: null,
            last_error_at: "2026-12-05T12:00:28Z",
            last_error_message: "Adaption AI authentication failed (HTTP 401).",
          }),
        );
      }
      if (url.includes("/api/v1/incidents/8/investigations")) {
        return Promise.resolve(
          jsonResponse([
            {
              id: 22,
              incident_id: 8,
              provider: "adaption",
              model: "adaption/test-model",
              status: "FAILED",
              trigger_type: "MANUAL",
              report: null,
              error_code: "AUTH_ERROR",
              error_message: "Adaption AI authentication failed (HTTP 401).",
              created_at: "2026-12-05T12:00:25Z",
              started_at: "2026-12-05T12:00:26Z",
              completed_at: "2026-12-05T12:00:27Z",
              duration_ms: 95.0,
            },
            {
              id: 21,
              incident_id: 8,
              provider: "local_fallback",
              model: "deterministic-summary-v1",
              status: "COMPLETED",
              trigger_type: "AUTOMATIC",
              report: {
                ...SAMPLE_AI_REPORT,
                hypotheses: [],
                overall_confidence: "INSUFFICIENT_EVIDENCE",
              },
              error_code: null,
              error_message: null,
              created_at: "2026-12-05T12:00:20Z",
              started_at: "2026-12-05T12:00:20Z",
              completed_at: "2026-12-05T12:00:21Z",
              duration_ms: 12.0,
            },
          ]),
        );
      }
      if (url.includes("/api/v1/investigations/22/evidence")) {
        return Promise.resolve(jsonResponse({ investigation_id: 22, items: [] }));
      }
      if (url.includes("/api/v1/investigations/21/evidence")) {
        return Promise.resolve(jsonResponse({ investigation_id: 21, items: [] }));
      }
      if (url.includes("/api/v1/incidents/8/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 8, events: [] }));
      }
      if (url.includes("/api/v1/incidents/8/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 8, items: [] }));
      }
      if (url.includes("/api/v1/incidents/8")) {
        return Promise.resolve(jsonResponse(buildIncidentDetail(8)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByText("Investigation Failed (AUTH_ERROR)"),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText("Adaption AI authentication failed (HTTP 401)."),
    ).toBeInTheDocument();
    expect(screen.getByText("Investigation History (2)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View" }));

    await waitFor(() => {
      expect(screen.getByText("Local fallback (not AI)")).toBeInTheDocument();
    });
    expect(
      screen.getByText("No root-cause hypotheses produced."),
    ).toBeInTheDocument();
  });
});
