import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { createAppQueryClient } from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildIncident(id = 20) {
  const now = "2026-12-05T15:00:00Z";
  return {
    id,
    incident_key: "D001:demo-shop:demo-shop",
    rule_id: "D001",
    title: "Demo Shop service unreachable",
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
  };
}

describe("Phase 5 RecoveryVerificationPanel", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("polls PENDING/VERIFYING states and displays VERIFIED outcome cleanly", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.pushState({}, "", "/incidents/20");

    let stage: "pending" | "verifying" | "verified" = "pending";

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/incidents/20/verification")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 20,
            execution_id: 301,
            execution_status: "SUCCEEDED",
            execution_action: "START_SERVICE",
            execution_target: "demo-shop",
            execution_verification_status: stage.toUpperCase(),
            max_runs: 3,
            can_retry: false,
            retry_disabled_reason: "Active or verified",
            latest: {
              id: 501,
              execution_id: 301,
              incident_id: 20,
              run_number: 1,
              status: stage.toUpperCase(),
              required_passes: 6,
              current_streak: stage === "pending" ? 0 : stage === "verifying" ? 2 : 6,
              total_checks: stage === "pending" ? 0 : 8,
              passed_checks: stage === "pending" ? 0 : 8,
              baseline_started_at: "2026-12-05T15:00:10Z",
              failure_reason: null,
              started_at: "2026-12-05T15:00:11Z",
              deadline_at: "2026-12-05T15:03:11Z",
              completed_at: stage === "verified" ? "2026-12-05T15:01:10Z" : null,
              created_at: "2026-12-05T15:00:10Z",
              observations:
                stage === "pending"
                  ? []
                  : [
                      {
                        id: 1,
                        verification_id: 501,
                        cycle_number: 1,
                        check_type: "CONTAINER_RUNNING",
                        result: "PASS",
                        observed_value: "running (started_at=2026-12-05T15:00:10Z)",
                        expected_condition: "Container running cleanly",
                        evidence: {},
                        observed_at: "2026-12-05T15:00:15Z",
                      },
                    ],
            },
            history: [],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/20/investigations")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/20/recovery-plans")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/20/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 20, events: [] }));
      }
      if (url.includes("/api/v1/incidents/20/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 20, items: [] }));
      }
      if (url.includes("/api/v1/incidents/20")) {
        return Promise.resolve(jsonResponse(buildIncident(20)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("Execution: SUCCEEDED")).toBeInTheDocument();
      expect(screen.getByText("Verification: PENDING")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Retry Verification" })).not.toBeInTheDocument();

    stage = "verifying";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    await waitFor(() => {
      expect(screen.getByText("Verification: VERIFYING")).toBeInTheDocument();
      expect(screen.getByText("CONTAINER_RUNNING")).toBeInTheDocument();
    });

    stage = "verified";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    await waitFor(() => {
      expect(screen.getByText("Verification: VERIFIED")).toBeInTheDocument();
    });
  });

  it("shows Execution: SUCCEEDED + Verification: FAILED and submits Retry Verification", async () => {
    window.history.pushState({}, "", "/incidents/21");
    let retried = false;

    const makeDetail = () => ({
      incident_id: 21,
      execution_id: 302,
      execution_status: "SUCCEEDED",
      execution_action: "START_SERVICE",
      execution_target: "demo-shop",
      execution_verification_status: retried ? "PENDING" : "FAILED",
      max_runs: 3,
      can_retry: !retried,
      retry_disabled_reason: retried ? "Active run" : null,
      latest: {
        id: retried ? 602 : 601,
        execution_id: 302,
        incident_id: 21,
        run_number: retried ? 2 : 1,
        status: retried ? "PENDING" : "FAILED",
        required_passes: 6,
        current_streak: 0,
        total_checks: retried ? 0 : 4,
        passed_checks: retried ? 0 : 2,
        baseline_started_at: "2026-12-05T15:00:10Z",
        failure_reason: retried ? null : "DEMO_SHOP_HEALTH returned HTTP 503.",
        started_at: "2026-12-05T15:00:11Z",
        deadline_at: "2026-12-05T15:03:11Z",
        completed_at: retried ? null : "2026-12-05T15:03:11Z",
        created_at: "2026-12-05T15:00:10Z",
        observations: retried
          ? []
          : [
              {
                id: 11,
                verification_id: 601,
                cycle_number: 1,
                check_type: "DEMO_SHOP_HEALTH",
                result: "FAIL",
                observed_value: "HTTP 503 (unavailable)",
                expected_condition: "GET /api/v1/health returns HTTP 200",
                evidence: {},
                observed_at: "2026-12-05T15:00:15Z",
              },
            ],
      },
      history: retried
        ? [
            {
              id: 602,
              execution_id: 302,
              incident_id: 21,
              run_number: 2,
              status: "PENDING",
              required_passes: 6,
              current_streak: 0,
              total_checks: 0,
              passed_checks: 0,
              baseline_started_at: null,
              failure_reason: null,
              started_at: null,
              deadline_at: "2026-12-05T15:06:11Z",
              completed_at: null,
              created_at: "2026-12-05T15:03:15Z",
              observations: [],
            },
            {
              id: 601,
              execution_id: 302,
              incident_id: 21,
              run_number: 1,
              status: "FAILED",
              required_passes: 6,
              current_streak: 0,
              total_checks: 4,
              passed_checks: 2,
              baseline_started_at: null,
              failure_reason: "DEMO_SHOP_HEALTH returned HTTP 503.",
              started_at: null,
              deadline_at: "2026-12-05T15:03:11Z",
              completed_at: "2026-12-05T15:03:11Z",
              created_at: "2026-12-05T15:00:10Z",
              observations: [],
            },
          ]
        : [],
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.includes("/api/v1/recovery-executions/302/verification/retry") && method === "POST") {
        retried = true;
        return Promise.resolve(jsonResponse(makeDetail().latest, 202));
      }
      if (url.includes("/api/v1/incidents/21/verification")) {
        return Promise.resolve(jsonResponse(makeDetail()));
      }
      if (url.includes("/api/v1/incidents/21/investigations")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/21/recovery-plans")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/21/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 21, events: [] }));
      }
      if (url.includes("/api/v1/incidents/21/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 21, items: [] }));
      }
      if (url.includes("/api/v1/incidents/21")) {
        return Promise.resolve(jsonResponse(buildIncident(21)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("Execution: SUCCEEDED")).toBeInTheDocument();
      expect(screen.getByText("Verification: FAILED")).toBeInTheDocument();
    });
    expect(screen.getByText("DEMO_SHOP_HEALTH returned HTTP 503.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Retry Actor"), {
      target: { value: "alice" },
    });
    fireEvent.change(screen.getByLabelText("Retry Operator Token"), {
      target: { value: "valid-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Retry Verification" }));

    await waitFor(() => {
      expect(screen.getByText("Verification: PENDING")).toBeInTheDocument();
      expect(screen.getByText("Verification Run History (2)")).toBeInTheDocument();
    });
  });

  it("renders INCONCLUSIVE and TIMED_OUT history runs and hides retry when disabled", async () => {
    window.history.pushState({}, "", "/incidents/22");

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/incidents/22/verification")) {
        return Promise.resolve(
          jsonResponse({
            incident_id: 22,
            execution_id: 303,
            execution_status: "SUCCEEDED",
            execution_action: "RESTART_SERVICE",
            execution_target: "demo-shop",
            execution_verification_status: "TIMED_OUT",
            max_runs: 2,
            can_retry: false,
            retry_disabled_reason: "Maximum verification runs (2) reached.",
            latest: {
              id: 702,
              execution_id: 303,
              incident_id: 22,
              run_number: 2,
              status: "TIMED_OUT",
              required_passes: 6,
              current_streak: 4,
              total_checks: 16,
              passed_checks: 16,
              baseline_started_at: "2026-12-05T15:00:10Z",
              failure_reason: "Timed out waiting for Phase 2 resolution.",
              started_at: "2026-12-05T15:05:00Z",
              deadline_at: "2026-12-05T15:08:00Z",
              completed_at: "2026-12-05T15:08:00Z",
              created_at: "2026-12-05T15:05:00Z",
              observations: [],
            },
            history: [
              {
                id: 702,
                execution_id: 303,
                incident_id: 22,
                run_number: 2,
                status: "TIMED_OUT",
                required_passes: 6,
                current_streak: 4,
                total_checks: 16,
                passed_checks: 16,
                baseline_started_at: null,
                failure_reason: "Timed out waiting for Phase 2 resolution.",
                started_at: "2026-12-05T15:05:00Z",
                deadline_at: "2026-12-05T15:08:00Z",
                completed_at: "2026-12-05T15:08:00Z",
                created_at: "2026-12-05T15:05:00Z",
                observations: [],
              },
              {
                id: 701,
                execution_id: 303,
                incident_id: 22,
                run_number: 1,
                status: "INCONCLUSIVE",
                required_passes: 6,
                current_streak: 0,
                total_checks: 4,
                passed_checks: 2,
                baseline_started_at: null,
                failure_reason: "Required telemetry missing (UNKNOWN).",
                started_at: "2026-12-05T15:00:00Z",
                deadline_at: "2026-12-05T15:03:00Z",
                completed_at: "2026-12-05T15:03:00Z",
                created_at: "2026-12-05T15:00:00Z",
                observations: [],
              },
            ],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/22/investigations")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/22/recovery-plans")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes("/api/v1/incidents/22/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 22, events: [] }));
      }
      if (url.includes("/api/v1/incidents/22/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 22, items: [] }));
      }
      if (url.includes("/api/v1/incidents/22")) {
        return Promise.resolve(jsonResponse(buildIncident(22)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("Verification: TIMED_OUT")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Retry Verification" })).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await waitFor(() => {
      expect(screen.getByText("Verification: INCONCLUSIVE")).toBeInTheDocument();
      expect(screen.getByText("Required telemetry missing (UNKNOWN).")).toBeInTheDocument();
    });
  });
});
