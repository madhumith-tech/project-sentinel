export type InvestigationStatus = "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED";
export type InvestigationTriggerType = "AUTOMATIC" | "MANUAL";
export type ConfidenceLevel =
  | "HIGH"
  | "MEDIUM"
  | "LOW"
  | "INSUFFICIENT_EVIDENCE";

export interface InvestigationAssessment {
  what_happened: string;
  affected_service: string;
  affected_component: string;
  impact: string;
  evidence_quality: "GOOD" | "PARTIAL" | "INSUFFICIENT";
}

export interface InvestigationHypothesis {
  description: string;
  confidence: ConfidenceLevel;
  supporting_refs: string[];
  contradicting_refs: string[];
  explanation: string;
  how_to_verify: string;
}

export interface RecommendedAction {
  description: string;
  type: "INVESTIGATE" | "MONITOR" | "MITIGATE";
  risk_level: "LOW" | "MEDIUM" | "HIGH";
  requires_approval: boolean;
  verification_steps: string[];
}

export interface InvestigationReport {
  summary: string;
  assessment: InvestigationAssessment;
  hypotheses: InvestigationHypothesis[];
  alternative_explanations: string[];
  missing_evidence: string[];
  recommended_actions: RecommendedAction[];
  overall_confidence: ConfidenceLevel;
}

export interface Investigation {
  id: number;
  incident_id: number;
  provider: string;
  model: string;
  status: InvestigationStatus;
  trigger_type: InvestigationTriggerType;
  report: InvestigationReport | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
}

export interface InvestigationListResponse {
  items: Investigation[];
  total: number;
  limit: number;
  offset: number;
}

export interface InvestigationEvidenceItem {
  id: number;
  investigation_id: number;
  ref: string;
  evidence_type: string;
  source: string;
  observed_at: string | null;
  summary: string;
  data: Record<string, unknown>;
}

export interface InvestigationEvidenceResponse {
  investigation_id: number;
  items: InvestigationEvidenceItem[];
}

export interface AIStatusResponse {
  enabled: boolean;
  configured: boolean;
  provider: string;
  model: string;
  auto_investigate: boolean;
  auto_investigate_delay_seconds: number;
  active_investigations: number;
  last_success_at: string | null;
  last_error_at: string | null;
  last_error_message: string | null;
}
