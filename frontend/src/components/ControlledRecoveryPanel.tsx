import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  approveRecoveryPlan,
  executeRecoveryPlan,
  fetchIncidentRecoveryPlans,
  fetchRecoveryStatus,
  generateRecoveryPlan,
  rejectRecoveryPlan,
} from "../services/recoveryApi";
import type { RecoveryPlan } from "../types/recovery";

interface ControlledRecoveryPanelProps {
  incidentId: number;
  incidentStatus: string;
  hasCompletedInvestigation: boolean;
  refreshMs: number;
}

function planStatusClass(status: RecoveryPlan["status"]): string {
  switch (status) {
    case "VALIDATED":
      return "status-healthy";
    case "REJECTED":
      return "status-unavailable";
    default:
      return "status-loading";
  }
}

function execStatusClass(status: string): string {
  switch (status) {
    case "SUCCEEDED":
      return "status-healthy";
    case "FAILED":
      return "status-unavailable";
    case "QUEUED":
    case "RUNNING":
      return "status-loading";
    default:
      return "status-unknown";
  }
}

export function ControlledRecoveryPanel({
  incidentId,
  incidentStatus,
  hasCompletedInvestigation,
  refreshMs,
}: ControlledRecoveryPanelProps) {
  const queryClient = useQueryClient();
  const [selectedPlanId, setSelectedPlanId] = useState<number | null>(null);
  const [actor, setActor] = useState("operator");
  const [operatorToken, setOperatorToken] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [confirmExecuteOpen, setConfirmExecuteOpen] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const recoveryStatusQuery = useQuery({
    queryKey: ["recovery-status"],
    queryFn: fetchRecoveryStatus,
    staleTime: 15_000,
  });

  const plansQuery = useQuery({
    queryKey: ["incident-recovery-plans", incidentId],
    queryFn: () => fetchIncidentRecoveryPlans(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: (query) => {
      const items = query.state.data;
      const hasActiveExec =
        Array.isArray(items) &&
        items.some(
          (plan) =>
            plan.execution &&
            (plan.execution.status === "QUEUED" ||
              plan.execution.status === "RUNNING"),
        );
      return hasActiveExec ? 1500 : refreshMs;
    },
  });

  const invalidateRecoveryQueries = () => {
    void queryClient.invalidateQueries({
      queryKey: ["incident-recovery-plans", incidentId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["incident-verification", incidentId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["incident-timeline", incidentId],
    });
    void queryClient.invalidateQueries({ queryKey: ["recovery-status"] });
  };

  const generateMutation = useMutation({
    mutationFn: () => generateRecoveryPlan(incidentId),
    onSuccess: (created) => {
      setValidationError(null);
      setSelectedPlanId(created.id);
      invalidateRecoveryQueries();
    },
  });

  const approveMutation = useMutation({
    mutationFn: approveRecoveryPlan,
    onSuccess: (updated) => {
      setValidationError(null);
      setSelectedPlanId(updated.id);
      invalidateRecoveryQueries();
    },
  });

  const rejectMutation = useMutation({
    mutationFn: rejectRecoveryPlan,
    onSuccess: (updated) => {
      setValidationError(null);
      setSelectedPlanId(updated.id);
      invalidateRecoveryQueries();
    },
  });

  const executeMutation = useMutation({
    mutationFn: executeRecoveryPlan,
    onSuccess: () => {
      setValidationError(null);
      setConfirmExecuteOpen(false);
      invalidateRecoveryQueries();
    },
  });

  const plans = Array.isArray(plansQuery.data) ? plansQuery.data : [];
  const selectedPlan =
    plans.find((p) => p.id === selectedPlanId) ?? plans[0] ?? null;

  const recoveryStatus =
    recoveryStatusQuery.data &&
    typeof recoveryStatusQuery.data.enabled === "boolean"
      ? recoveryStatusQuery.data
      : null;
  const recoveryDisabled = recoveryStatus !== null && !recoveryStatus.enabled;
  const isResolved = incidentStatus === "RESOLVED";
  const canGenerate =
    !isResolved && hasCompletedInvestigation && !recoveryDisabled;

  const activeError =
    validationError ??
    (generateMutation.isError && generateMutation.error instanceof Error
      ? generateMutation.error.message
      : null) ??
    (approveMutation.isError && approveMutation.error instanceof Error
      ? approveMutation.error.message
      : null) ??
    (rejectMutation.isError && rejectMutation.error instanceof Error
      ? rejectMutation.error.message
      : null) ??
    (executeMutation.isError && executeMutation.error instanceof Error
      ? executeMutation.error.message
      : null);

  const handleApprove = () => {
    if (!selectedPlan) return;
    if (!actor.trim() || !operatorToken.trim()) {
      setValidationError(
        "Operator name and operator token are required to approve.",
      );
      return;
    }
    setValidationError(null);
    approveMutation.mutate({
      planId: selectedPlan.id,
      actor: actor.trim(),
      reason: decisionReason.trim() || undefined,
      operatorToken,
    });
  };

  const handleReject = () => {
    if (!selectedPlan) return;
    if (!actor.trim() || !operatorToken.trim() || !decisionReason.trim()) {
      setValidationError(
        "Operator name, operator token, and rejection reason are required to reject.",
      );
      return;
    }
    setValidationError(null);
    rejectMutation.mutate({
      planId: selectedPlan.id,
      actor: actor.trim(),
      reason: decisionReason.trim(),
      operatorToken,
    });
  };

  const handleOpenConfirm = () => {
    if (!actor.trim() || !operatorToken.trim()) {
      setValidationError(
        "Operator name and operator token are required before executing.",
      );
      return;
    }
    setValidationError(null);
    setConfirmExecuteOpen(true);
  };

  const handleConfirmExecute = () => {
    if (!selectedPlan) return;
    executeMutation.mutate({
      planId: selectedPlan.id,
      actor: actor.trim(),
      operatorToken,
    });
  };

  const policyChecks = Array.isArray(selectedPlan?.policy_result?.checks)
    ? selectedPlan.policy_result.checks
    : [];

  return (
    <section aria-labelledby="controlled-recovery-heading">
      <div className="section-header">
        <div>
          <h3 id="controlled-recovery-heading" className="section-title">
            Controlled Recovery
          </h3>
          <p className="page-subtitle">
            Deterministic plan · policy check · human operator approval · allowlisted action
          </p>
        </div>
        <div className="controls-bar">
          {recoveryStatus && (
            <>
              <span className="meta-pill">
                Recovery:{" "}
                <strong>
                  {recoveryStatus.enabled ? "Enabled" : "Disabled (no token)"}
                </strong>
              </span>
              <span className="meta-pill">
                Mode:{" "}
                <strong>
                  {recoveryStatus.autonomous_mode_enabled
                    ? "Mode 2 (Autonomous LOW-risk)"
                    : "Mode 1 (Human Approval)"}
                </strong>
              </span>
            </>
          )}
          <button
            type="button"
            className="refresh-button"
            disabled={!canGenerate || generateMutation.isPending}
            onClick={() => generateMutation.mutate()}
          >
            {generateMutation.isPending
              ? "Generating Plan..."
              : plans.length > 0
                ? "Generate New Plan"
                : "Generate Recovery Plan"}
          </button>
        </div>
      </div>

      {recoveryDisabled && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Recovery Disabled</strong>
            <span>
              {recoveryStatus?.disabled_reason ??
                "RECOVERY_OPERATOR_TOKEN is unset on Sentinel backend."}
            </span>
          </div>
        </div>
      )}

      {!recoveryDisabled && !hasCompletedInvestigation && !isResolved && (
        <div className="empty-panel">
          A completed investigation is required before generating a recovery plan.
        </div>
      )}

      {activeError && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Recovery Action Refused</strong>
            <span>{activeError}</span>
          </div>
        </div>
      )}

      {plansQuery.isLoading ? (
        <div className="empty-panel">Loading recovery plans...</div>
      ) : plansQuery.isError ? (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Recovery Plans Unavailable</strong>
            <span>
              {plansQuery.error instanceof Error
                ? plansQuery.error.message
                : "Could not load recovery plans."}
            </span>
          </div>
        </div>
      ) : !selectedPlan ? (
        hasCompletedInvestigation && !recoveryDisabled ? (
          <div className="empty-panel">
            No recovery plan generated yet. Click{" "}
            <strong>Generate Recovery Plan</strong> to evaluate policy rules and live container state.
          </div>
        ) : null
      ) : (
        <div className="ai-panel">
          <div className="ai-header-bar">
            <div className="header-meta">
              <span className={`status-badge ${planStatusClass(selectedPlan.status)}`}>
                Plan: {selectedPlan.status}
              </span>
              <span className="meta-pill">
                Action: <strong>{selectedPlan.action}</strong>
              </span>
              {Boolean(
                (
                  selectedPlan.policy_result as {
                    remediation_params?: { fault_id?: string };
                  }
                )?.remediation_params?.fault_id,
              ) && (
                <span className="meta-pill">
                  Fault:{" "}
                  <strong>
                    {
                      (
                        selectedPlan.policy_result as {
                          remediation_params?: { fault_id?: string };
                        }
                      ).remediation_params?.fault_id
                    }
                  </strong>
                </span>
              )}
              <span className="meta-pill">
                Target: <strong>{selectedPlan.target ?? "None"}</strong>
              </span>
              <span className="meta-pill">
                Risk: <strong>{selectedPlan.risk}</strong>
              </span>
            </div>
            {selectedPlan.approval && (
              <span className="status-badge status-unknown">
                Approval: {selectedPlan.approval.status}
              </span>
            )}
          </div>

          {selectedPlan.action === "NO_SAFE_ACTION" ? (
            <div className="status-card">
              <div className="status-card-top">
                <h4 className="fault-card-title">No Safe Automated Action</h4>
                <span className="status-badge status-unknown">
                  Manual investigation required
                </span>
              </div>
              <p className="status-card-detail" style={{ color: "var(--text-primary)" }}>
                {selectedPlan.reason}
              </p>
            </div>
          ) : (
            <div className="status-card">
              <h4 className="fault-card-title">Plan Summary &amp; Policy Result</h4>
              <p className="status-card-detail" style={{ color: "var(--text-primary)" }}>
                {selectedPlan.reason}
              </p>
              <div className="fault-meta-line">
                Policy Allowed:{" "}
                <strong>{selectedPlan.policy_result?.allowed ? "YES" : "NO"}</strong> ·{" "}
                {selectedPlan.policy_result?.reason}
              </div>
            </div>
          )}

          {policyChecks.length > 0 && (
            <div className="status-card">
              <h4 className="fault-card-title">Policy Checks</h4>
              <div className="monitor-panel">
                {policyChecks.map((chk) => (
                  <div key={chk.name} className="monitor-row">
                    <span className="monitor-label">{chk.name}</span>
                    <span className="monitor-endpoint">{chk.detail}</span>
                    <span
                      className={`status-badge ${
                        chk.passed ? "status-healthy" : "status-unavailable"
                      }`}
                    >
                      {chk.passed ? "PASS" : "BLOCK"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {selectedPlan.status === "VALIDATED" &&
            selectedPlan.approval &&
            !selectedPlan.execution &&
            (selectedPlan.approval.status === "PENDING" ||
              selectedPlan.approval.status === "APPROVED") && (
              <div className="status-card">
                <h4 className="fault-card-title">Operator Authorization</h4>
                <div className="fault-meta-line">
                  Expires at:{" "}
                  {new Date(selectedPlan.approval.expires_at).toLocaleString()}
                  {selectedPlan.approval.actor
                    ? ` · Decided by ${selectedPlan.approval.actor}`
                    : ""}
                </div>
                <div className="controls-bar" style={{ marginTop: "0.75rem" }}>
                  <label className="control-label">
                    Actor
                    <input
                      type="text"
                      className="control-input"
                      aria-label="Recovery Actor"
                      value={actor}
                      onChange={(e) => setActor(e.target.value)}
                    />
                  </label>
                  <label className="control-label">
                    Operator Token
                    <input
                      type="password"
                      className="control-input"
                      aria-label="Operator Token"
                      placeholder="Enter X-Operator-Token"
                      value={operatorToken}
                      onChange={(e) => setOperatorToken(e.target.value)}
                    />
                  </label>
                  <label className="control-label">
                    Reason
                    <input
                      type="text"
                      className="control-input"
                      aria-label="Decision Reason"
                      placeholder="Required for reject"
                      value={decisionReason}
                      onChange={(e) => setDecisionReason(e.target.value)}
                    />
                  </label>
                </div>

                <div className="controls-bar" style={{ marginTop: "0.75rem" }}>
                  {selectedPlan.approval.status === "PENDING" && (
                    <>
                      <button
                        type="button"
                        className="refresh-button"
                        disabled={approveMutation.isPending || rejectMutation.isPending}
                        onClick={handleApprove}
                      >
                        {approveMutation.isPending ? "Approving..." : "Approve Plan"}
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={approveMutation.isPending || rejectMutation.isPending}
                        onClick={handleReject}
                      >
                        {rejectMutation.isPending ? "Rejecting..." : "Reject Plan"}
                      </button>
                    </>
                  )}
                  {selectedPlan.approval.status === "APPROVED" && (
                    <button
                      type="button"
                      className="refresh-button"
                      disabled={isResolved || executeMutation.isPending}
                      onClick={handleOpenConfirm}
                    >
                      Execute Recovery
                    </button>
                  )}
                </div>

                {confirmExecuteOpen && (
                  <div
                    role="dialog"
                    aria-label="Confirm Recovery Execution"
                    className="ai-subcard"
                    style={{ marginTop: "0.75rem" }}
                  >
                    <strong>Confirm Recovery Execution</strong>
                    <p className="status-card-detail">
                      Execute <code>{selectedPlan.action}</code> on target{" "}
                      <code>{selectedPlan.target}</code> (Risk: {selectedPlan.risk})?
                      Executed actions confirm container runtime state only and do{" "}
                      <strong>not</strong> mark the incident resolved.
                    </p>
                    <div className="controls-bar">
                      <button
                        type="button"
                        className="refresh-button"
                        disabled={executeMutation.isPending}
                        onClick={handleConfirmExecute}
                      >
                        {executeMutation.isPending ? "Executing..." : "Confirm Execute"}
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => setConfirmExecuteOpen(false)}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

          {selectedPlan.execution && (
            <div className="status-card">
              <div className="status-card-top">
                <h4 className="fault-card-title">
                  Execution #{selectedPlan.execution.id}
                </h4>
                <div className="header-meta">
                  <span
                    className={`status-badge ${execStatusClass(
                      selectedPlan.execution.status,
                    )}`}
                  >
                    {selectedPlan.execution.status}
                  </span>
                  {selectedPlan.execution.status === "SUCCEEDED" && (
                    <span className="status-badge status-unknown">
                      Executed, recovery not verified
                    </span>
                  )}
                </div>
              </div>
              <div className="fault-meta-line">
                Action: {selectedPlan.execution.action} on{" "}
                <code>{selectedPlan.execution.target}</code> · Verification:{" "}
                <code>{selectedPlan.execution.verification_status}</code>
              </div>
              {selectedPlan.execution.error_message && (
                <div className="alert-banner" role="alert" style={{ marginTop: "0.5rem" }}>
                  <div>
                    <strong>
                      Execution Failed (
                      {selectedPlan.execution.error_code ?? "ERROR"})
                    </strong>
                    <span>{selectedPlan.execution.error_message}</span>
                  </div>
                </div>
              )}
              {(selectedPlan.execution.before_state ||
                selectedPlan.execution.after_state) && (
                <pre className="evidence-json" style={{ marginTop: "0.5rem" }}>
                  {JSON.stringify(
                    {
                      before_state: selectedPlan.execution.before_state,
                      after_state: selectedPlan.execution.after_state,
                    },
                    null,
                    2,
                  )}
                </pre>
              )}
            </div>
          )}

          {plans.length > 1 && (
            <div className="status-card">
              <h4 className="fault-card-title">
                Recovery Plan History ({plans.length})
              </h4>
              <div className="monitor-panel">
                {plans.map((p) => (
                  <div key={p.id} className="monitor-row">
                    <span className="monitor-label">
                      Plan #{p.id} · {p.action}
                    </span>
                    <span className="monitor-endpoint">
                      {p.status} · Approval: {p.approval?.status ?? "N/A"}
                      {p.execution ? ` · Exec: ${p.execution.status}` : ""}
                    </span>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => setSelectedPlanId(p.id)}
                    >
                      {selectedPlan.id === p.id ? "Viewing" : "View"}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
