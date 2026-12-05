export type VerificationStatus =
  | "NOT_VERIFIED"
  | "PENDING"
  | "VERIFYING"
  | "VERIFIED"
  | "FAILED"
  | "INCONCLUSIVE"
  | "TIMED_OUT";

export type ObservationResult = "PASS" | "FAIL" | "UNKNOWN";

export interface VerificationObservation {
  id: number;
  verification_id: number;
  cycle_number: number;
  check_type: string;
  result: ObservationResult;
  observed_value: string | null;
  expected_condition: string;
  evidence: Record<string, unknown>;
  observed_at: string;
}

export interface RecoveryVerificationRun {
  id: number;
  execution_id: number;
  incident_id: number;
  run_number: number;
  status: VerificationStatus;
  required_passes: number;
  current_streak: number;
  total_checks: number;
  passed_checks: number;
  baseline_started_at: string | null;
  failure_reason: string | null;
  started_at: string | null;
  deadline_at: string;
  completed_at: string | null;
  created_at: string;
  observations: VerificationObservation[];
}

export interface MetricComparisonRow {
  metric_name: string;
  service: string | null;
  unit: string;
  before_value: number | null;
  after_value: number | null;
  delta: number | null;
  improved: boolean | null;
}

export interface IncidentVerificationDetail {
  incident_id: number;
  execution_id: number | null;
  execution_status: string | null;
  execution_action: string | null;
  execution_target: string | null;
  execution_verification_status: string | null;
  outcome_label?: string;
  next_suggested_action?: string | null;
  max_runs: number;
  can_retry: boolean;
  retry_disabled_reason: string | null;
  latest: RecoveryVerificationRun | null;
  history: RecoveryVerificationRun[];
  before_after_metrics?: MetricComparisonRow[];
}
