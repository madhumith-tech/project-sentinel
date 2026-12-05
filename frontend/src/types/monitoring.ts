export type HealthLabel = "healthy" | "degraded" | "unavailable" | "unknown";

export interface CollectorStatus {
  monitoring_enabled: boolean;
  running: boolean;
  stale: boolean;
  stale_since: string | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  consecutive_failures: number;
  last_error: string | null;
  last_cycle_duration_ms: number | null;
}

export interface LatestMetricValue {
  metric_name: string;
  labels: Record<string, string>;
  value: number | null;
  reason: "no_recent_traffic" | "unavailable" | "stale" | null;
  collected_at: string | null;
}

export interface IncidentSummary {
  id: number;
  incident_key: string;
  rule_id: string;
  title: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  status: "OPEN" | "ACKNOWLEDGED" | "RESOLVED";
  affected_service: string;
  affected_component: string;
  started_at: string;
  last_observed_at: string;
  resolved_at: string | null;
  peak_value: number | null;
}

export interface MonitoringOverviewResponse {
  server_time: string;
  collector: CollectorStatus;
  demo_shop_status: HealthLabel;
  components: {
    product_api: HealthLabel;
    payment_api: HealthLabel;
    database: HealthLabel;
  };
  latest_metrics: LatestMetricValue[];
  active_incidents: {
    total: number;
    by_severity: Record<string, number>;
  };
  recent_incidents: IncidentSummary[];
}

export interface MonitoringConfigResponse {
  monitoring_enabled: boolean;
  monitoring_interval_seconds: number;
  monitoring_request_timeout_seconds: number;
  rate_window_seconds: number;
  rate_min_requests: number;
  metric_retention_hours: number;
  detection_min_samples: number;
  detection_sustain_seconds: number;
  detection_unavailable_sustain_seconds: number;
  recovery_confirm_seconds: number;
  error_rate_threshold: number;
  latency_p95_threshold_seconds: number;
  db_latency_threshold_seconds: number;
  db_latency_threshold_ms: number;
}

export interface MetricHistoryPoint {
  timestamp: string;
  value: number | null;
}

export interface MetricHistoryResponse {
  metric: string;
  service: string | null;
  component: string | null;
  from_time: string;
  to_time: string;
  bucket_seconds: number;
  points: MetricHistoryPoint[];
}

export interface IncidentDetail {
  id: number;
  incident_key: string;
  rule_id: string;
  title: string;
  description: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  status: "OPEN" | "ACKNOWLEDGED" | "RESOLVED";
  affected_service: string;
  affected_component: string;
  started_at: string;
  last_observed_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  peak_value: number | null;
  peak_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface IncidentListResponse {
  items: IncidentDetail[];
  total: number;
  limit: number;
  offset: number;
}

export interface IncidentEvent {
  id: number;
  incident_id: number;
  event_type: string;
  message: string;
  details: Record<string, unknown>;
  occurred_at: string;
}

export interface IncidentTimelineResponse {
  incident_id: number;
  events: IncidentEvent[];
}

export interface IncidentEvidenceItem {
  id: number;
  incident_id: number;
  evidence_ref: string;
  kind: string;
  captured_at: string;
  summary: string;
  data: Record<string, unknown>;
  is_current: boolean;
}

export interface IncidentEvidenceResponse {
  incident_id: number;
  items: IncidentEvidenceItem[];
}

export interface IncidentJourneyStage {
  stage_number: number;
  key: string;
  title: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "SKIPPED";
  timestamp: string | null;
  summary: string;
  details: Record<string, unknown>;
}

export interface IncidentJourneyResponse {
  incident_id: number;
  incident_status: string;
  current_stage: string;
  stages: IncidentJourneyStage[];
}
