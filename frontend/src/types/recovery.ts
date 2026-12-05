export type RecoveryAction =
  | "RESTART_SERVICE"
  | "START_SERVICE"
  | "DEACTIVATE_FAULT"
  | "NO_SAFE_ACTION";

export type RecoveryRisk = "LOW" | "MEDIUM" | "HIGH";
export type RecoveryPlanStatus = "PROPOSED" | "VALIDATED" | "REJECTED";
export type RecoveryApprovalStatus =
  | "PENDING"
  | "APPROVED"
  | "REJECTED"
  | "EXPIRED";
export type RecoveryExecutionStatus =
  | "QUEUED"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED";

export interface RecoveryPolicyCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface RecoveryPolicyResult {
  allowed: boolean;
  reason: string;
  checks: RecoveryPolicyCheck[];
}

export interface RecoveryApproval {
  id: number;
  plan_id: number;
  status: RecoveryApprovalStatus;
  actor: string | null;
  reason: string | null;
  expires_at: string;
  decided_at: string | null;
  created_at: string;
}

export interface RecoveryExecution {
  id: number;
  plan_id: number;
  incident_id: number;
  action: string;
  target: string;
  status: RecoveryExecutionStatus;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  verification_status: string;
  created_at: string;
}

export interface RecoveryPlan {
  id: number;
  incident_id: number;
  investigation_id: number;
  action: RecoveryAction;
  target: string | null;
  risk: RecoveryRisk;
  status: RecoveryPlanStatus;
  reason: string;
  policy_result: RecoveryPolicyResult;
  created_at: string;
  approval: RecoveryApproval | null;
  execution: RecoveryExecution | null;
}

export interface ContainerStateItem {
  target: string;
  exists: boolean;
  status: string;
  health: string | null;
  container_name: string | null;
  compose_project: string | null;
  compose_service: string | null;
}

export interface RecoveryStatusResponse {
  enabled: boolean;
  disabled_reason: string | null;
  executor_reachable: boolean;
  executor_error: string | null;
  allowlisted_targets: string[];
  allowed_actions: string[];
  approval_ttl_seconds: number;
  active_executions: number;
  autonomous_mode_enabled?: boolean;
  containers: ContainerStateItem[];
}

export interface RecoveryModeResponse {
  autonomous_mode_enabled: boolean;
  allowed_autonomous_action: string;
  allowed_autonomous_risk: string;
  updated_by: string;
}
