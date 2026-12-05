import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { createAppQueryClient } from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildIncident(id = 10) {
  const now = "2026-12-05T14:00:00Z";
  return {
    id,
    incident_key: "D001:demo-shop:demo-shop",
    rule_id: "D001",
    title: "Demo Shop service unreachable",
    description: "Demo Shop could not be reached.",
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

function buildCompletedInvestigation(incidentId = 10, invId = 40) {
  return [
    {
      id: invId,
      incident_id: incidentId,
      provider: "local_fallback",
      model: "deterministic-summary-v1",
      status: "COMPLETED",
      trigger_type: "AUTOMATIC",
      report: {
        summary: "Local fallback symptom summary",
        assessment: {
          what_happened: "Demo Shop unreachable",
          affected_service: "demo-shop",
          affected_component: "demo-shop",
          impact: "Service down",
          evidence_quality: "GOOD",
        },
        hypotheses: [],
        alternative_explanations: [],
        missing_evidence: [],
        recommended_actions: [],
        overall_confidence: "INSUFFICIENT_EVIDENCE",
      },
      error_code: null,
      error_message: null,
      created_at: "2026-12-05T14:00:20Z",
      started_at: "2026-12-05T14:00:20Z",
      completed_at: "2026-12-05T14:00:21Z",
      duration_ms: 15.0,
    },
  ];
}

describe("Phase 4 Controlled Recovery Panel", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("plans, denies invalid token, approves, confirms, executes, and shows not-verified badge", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.pushState({}, "", "/incidents/10");

    let stage: "none" | "planned" | "approved" | "running" | "succeeded" = "none";

    const basePlan = () => ({
      id: 55,
      incident_id: 10,
      investigation_id: 40,
      action: "START_SERVICE",
      target: "demo-shop",
      risk: "MEDIUM",
      status: "VALIDATED",
      reason: "Demo Shop container is exited while D001 reports unreachable.",
      policy_result: {
        allowed: true,
        reason: "Policy approved START_SERVICE on 'demo-shop' pending human approval.",
        checks: [
          { name: "target_allowlisted", passed: true, detail: "Allowlisted demo-shop" },
        ],
      },
      created_at: "2026-12-05T14:00:30Z",
      approval:
        stage === "none"
          ? null
          : {
              id: 77,
              plan_id: 55,
              status: stage === "planned" ? "PENDING" : "APPROVED",
              actor: stage === "planned" ? null : "alice",
              reason: stage === "planned" ? null : "Start stopped container",
              expires_at: "2026-12-05T14:10:30Z",
              decided_at: stage === "planned" ? null : "2026-12-05T14:01:00Z",
              created_at: "2026-12-05T14:00:30Z",
            },
      execution:
        stage === "running" || stage === "succeeded"
          ? {
              id: 88,
              plan_id: 55,
              incident_id: 10,
              action: "START_SERVICE",
              target: "demo-shop",
              status: stage === "running" ? "RUNNING" : "SUCCEEDED",
              before_state: { target: "demo-shop", status: "exited", exists: true },
              after_state:
                stage === "succeeded"
                  ? { target: "demo-shop", status: "running", exists: true }
                  : null,
              error_code: null,
              error_message: null,
              started_at: "2026-12-05T14:01:05Z",
              completed_at:
                stage === "succeeded" ? "2026-12-05T14:01:07Z" : null,
              verification_status: "NOT_VERIFIED",
              created_at: "2026-12-05T14:01:05Z",
            }
          : null,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.includes("/api/v1/recovery/status")) {
        return Promise.resolve(
          jsonResponse({
            enabled: true,
            disabled_reason: null,
            executor_reachable: true,
            executor_error: null,
            allowlisted_targets: ["demo-shop"],
            allowed_actions: ["RESTART_SERVICE", "START_SERVICE"],
            approval_ttl_seconds: 600,
            active_executions: 0,
            containers: [],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/10/recovery-plans") && method === "POST") {
        stage = "planned";
        return Promise.resolve(jsonResponse(basePlan(), 201));
      }
      if (url.includes("/api/v1/incidents/10/recovery-plans")) {
        return Promise.resolve(jsonResponse(stage === "none" ? [] : [basePlan()]));
      }
      if (url.includes("/api/v1/recovery-plans/55/approve") && method === "POST") {
        const hdrs = init?.headers as Record<string, string> | undefined;
        if (hdrs?.["X-Operator-Token"] !== "valid-op-token") {
          return Promise.resolve(
            jsonResponse({ detail: "Invalid or missing X-Operator-Token." }, 401),
          );
        }
        stage = "approved";
        return Promise.resolve(jsonResponse(basePlan()));
      }
      if (url.includes("/api/v1/recovery-plans/55/execute") && method === "POST") {
        stage = "running";
        return Promise.resolve(jsonResponse(basePlan().execution, 202));
      }
      if (url.includes("/api/v1/incidents/10/investigations")) {
        return Promise.resolve(jsonResponse(buildCompletedInvestigation(10)));
      }
      if (url.includes("/api/v1/investigations/40/evidence")) {
        return Promise.resolve(jsonResponse({ investigation_id: 40, items: [] }));
      }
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
            last_error_at: null,
            last_error_message: null,
          }),
        );
      }
      if (url.includes("/api/v1/incidents/10/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 10, events: [] }));
      }
      if (url.includes("/api/v1/incidents/10/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 10, items: [] }));
      }
      if (url.includes("/api/v1/incidents/10")) {
        return Promise.resolve(jsonResponse(buildIncident(10)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Generate Recovery Plan" }),
      ).toBeEnabled();
    });

    fireEvent.click(
      screen.getByRole("button", { name: "Generate Recovery Plan" }),
    );

    await waitFor(() => {
      expect(screen.getByText("START_SERVICE")).toBeInTheDocument();
    });

    // Wrong token returns 401
    fireEvent.change(screen.getByLabelText("Recovery Actor"), {
      target: { value: "alice" },
    });
    fireEvent.change(screen.getByLabelText("Operator Token"), {
      target: { value: "wrong-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve Plan" }));

    await waitFor(() => {
      expect(
        screen.getByText("Invalid or missing X-Operator-Token."),
      ).toBeInTheDocument();
    });

    // Correct token approves
    fireEvent.change(screen.getByLabelText("Operator Token"), {
      target: { value: "valid-op-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve Plan" }));

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Execute Recovery" }),
      ).toBeInTheDocument();
    });

    // Confirmation dialog before executing
    fireEvent.click(screen.getByRole("button", { name: "Execute Recovery" }));
    expect(
      screen.getByRole("dialog", { name: "Confirm Recovery Execution" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Confirm Execute" }));

    await waitFor(() => {
      expect(screen.getByText("RUNNING")).toBeInTheDocument();
    });

    stage = "succeeded";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });

    await waitFor(() => {
      expect(screen.getByText("SUCCEEDED")).toBeInTheDocument();
    });
    expect(
      screen.getByText("Executed, recovery not verified"),
    ).toBeInTheDocument();
  });

  it("renders NO_SAFE_ACTION and REJECT states clearly", async () => {
    window.history.pushState({}, "", "/incidents/11");

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.includes("/api/v1/recovery/status")) {
        return Promise.resolve(
          jsonResponse({
            enabled: true,
            disabled_reason: null,
            executor_reachable: true,
            executor_error: null,
            allowlisted_targets: ["demo-shop"],
            allowed_actions: ["RESTART_SERVICE", "START_SERVICE"],
            approval_ttl_seconds: 600,
            active_executions: 0,
            containers: [],
          }),
        );
      }
      if (url.includes("/api/v1/incidents/11/recovery-plans") && method === "GET") {
        return Promise.resolve(
          jsonResponse([
            {
              id: 90,
              incident_id: 11,
              investigation_id: 41,
              action: "NO_SAFE_ACTION",
              target: null,
              risk: "HIGH",
              status: "REJECTED",
              reason:
                "Manual investigation required: rule D004 affects component 'database'.",
              policy_result: {
                allowed: false,
                reason: "Manual investigation required.",
                checks: [
                  {
                    name: "safe_action_selected",
                    passed: false,
                    detail: "Database target blocked.",
                  },
                ],
              },
              created_at: "2026-12-05T14:00:30Z",
              approval: null,
              execution: null,
            },
          ]),
        );
      }
      if (url.includes("/api/v1/incidents/11/investigations")) {
        return Promise.resolve(jsonResponse(buildCompletedInvestigation(11, 41)));
      }
      if (url.includes("/api/v1/investigations/41/evidence")) {
        return Promise.resolve(jsonResponse({ investigation_id: 41, items: [] }));
      }
      if (url.includes("/api/v1/incidents/11/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 11, events: [] }));
      }
      if (url.includes("/api/v1/incidents/11/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 11, items: [] }));
      }
      if (url.includes("/api/v1/incidents/11")) {
        return Promise.resolve(
          jsonResponse({
            ...buildIncident(11),
            rule_id: "D004",
            affected_component: "database",
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByText("No Safe Automated Action")).toBeInTheDocument();
    });
    expect(
      screen.getByText("Manual investigation required"),
    ).toBeInTheDocument();
  });

  it("rejects a validated plan with actor, token, and reason", async () => {
    window.history.pushState({}, "", "/incidents/12");
    let rejected = false;

    const makePlan = () => ({
      id: 95,
      incident_id: 12,
      investigation_id: 42,
      action: "RESTART_SERVICE",
      target: "demo-shop",
      risk: "MEDIUM",
      status: rejected ? "REJECTED" : "VALIDATED",
      reason: "Rule D002 on payment-api.",
      policy_result: { allowed: true, reason: "Allowed pending approval", checks: [] },
      created_at: "2026-12-05T14:00:30Z",
      approval: {
        id: 99,
        plan_id: 95,
        status: rejected ? "REJECTED" : "PENDING",
        actor: rejected ? "alice" : null,
        reason: rejected ? "Wait for deploy" : null,
        expires_at: "2026-12-05T14:10:30Z",
        decided_at: rejected ? "2026-12-05T14:01:00Z" : null,
        created_at: "2026-12-05T14:00:30Z",
      },
      execution: null,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.includes("/api/v1/recovery/status")) {
        return Promise.resolve(
          jsonResponse({
            enabled: true,
            disabled_reason: null,
            executor_reachable: true,
            executor_error: null,
            allowlisted_targets: ["demo-shop"],
            allowed_actions: ["RESTART_SERVICE", "START_SERVICE"],
            approval_ttl_seconds: 600,
            active_executions: 0,
            containers: [],
          }),
        );
      }
      if (url.includes("/api/v1/recovery-plans/95/reject") && method === "POST") {
        rejected = true;
        return Promise.resolve(jsonResponse(makePlan()));
      }
      if (url.includes("/api/v1/incidents/12/recovery-plans")) {
        return Promise.resolve(jsonResponse([makePlan()]));
      }
      if (url.includes("/api/v1/incidents/12/investigations")) {
        return Promise.resolve(jsonResponse(buildCompletedInvestigation(12, 42)));
      }
      if (url.includes("/api/v1/investigations/42/evidence")) {
        return Promise.resolve(jsonResponse({ investigation_id: 42, items: [] }));
      }
      if (url.includes("/api/v1/incidents/12/timeline")) {
        return Promise.resolve(jsonResponse({ incident_id: 12, events: [] }));
      }
      if (url.includes("/api/v1/incidents/12/evidence")) {
        return Promise.resolve(jsonResponse({ incident_id: 12, items: [] }));
      }
      if (url.includes("/api/v1/incidents/12")) {
        return Promise.resolve(jsonResponse(buildIncident(12)));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = createAppQueryClient();
    render(<App queryClient={qc} />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Reject Plan" })).toBeInTheDocument();
    });

    // Missing reason validates inline before fetch
    fireEvent.change(screen.getByLabelText("Operator Token"), {
      target: { value: "valid-op-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reject Plan" }));
    expect(
      screen.getByText(/rejection reason are required to reject/i),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Decision Reason"), {
      target: { value: "Wait for deploy" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reject Plan" }));

    await waitFor(() => {
      expect(screen.getByText("Approval: REJECTED")).toBeInTheDocument();
    });
  });
});
