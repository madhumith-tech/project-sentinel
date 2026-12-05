export interface SimilarIncidentItem {
  incident_id: number;
  title: string;
  rule_id: string;
  affected_service: string;
  affected_component: string;
  status: string;
  started_at: string;
  score: number;
  matching_factors: string[];
  recovery_action: string | null;
  execution_status: string | null;
  verification_status: string | null;
  resolution_seconds: number | null;
}

export interface SimilarIncidentsResponse {
  incident_id: number;
  rule_id: string;
  affected_service: string;
  is_recurring: boolean;
  recurrence_count: number;
  recurrence_window_hours: number;
  similar_incidents: SimilarIncidentItem[];
}

export interface RecoveryEffectivenessItem {
  action: string;
  service: string;
  executed: number;
  execution_succeeded: number;
  execution_success_rate: number | null;
  verified: number;
  failed: number;
  inconclusive_or_timed_out: number;
  pending: number;
  finished_verifications: number;
  verified_rate: number | null;
  data_label: string;
  avg_resolution_seconds: number | null;
}

export interface RecoveryEffectivenessResponse {
  total_executions: number;
  items: RecoveryEffectivenessItem[];
}

export interface ServiceSummaryItem {
  service: string;
  incident_count: number;
  recurrences: number;
  most_common_rule: string | null;
  verified: number;
  finished_verifications: number;
  verified_rate: number | null;
  data_label: string;
  avg_resolution_seconds: number | null;
  median_resolution_seconds: number | null;
  risk_level: "LOW" | "MODERATE" | "HIGH";
  risk_reasons: string[];
}

export interface ServiceSummaryResponse {
  recurrence_window_hours: number;
  items: ServiceSummaryItem[];
}

export interface EarlyWarningEvaluation {
  service: string;
  metric: string;
  status: "warning" | "no warning" | "insufficient data";
  level: string | null;
  recent_value: number | null;
  baseline_value: number | null;
  incident_threshold: number;
  recent_samples: number;
  baseline_samples: number;
  recent_window_minutes: number;
  baseline_window_minutes: number;
  explanation: string;
  suggested_operator_check: string | null;
}

export interface OperationalInsightItem {
  id: number;
  type: "EARLY_WARNING" | "RECURRING_INCIDENT";
  service: string;
  incident_id: number | null;
  level: string;
  evidence: Record<string, unknown>;
  explanation: string;
  status: "ACTIVE" | "ACKNOWLEDGED" | "DISMISSED" | "EXPIRED";
  dedup_key: string;
  actor: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
  expires_at: string;
}

export interface OperationalInsightsListResponse {
  total: number;
  items: OperationalInsightItem[];
}

export interface IntelligenceOverviewResponse {
  total_incidents: number;
  active_incidents: number;
  recurring_patterns: number;
  active_insights: number;
  active_warnings: number;
  total_executions: number;
  verified_executions: number;
  finished_verifications: number;
  overall_verified_rate: number | null;
  metric_retention_hours: number;
  recurrence_window_hours: number;
  warning_evaluations: EarlyWarningEvaluation[];
}
