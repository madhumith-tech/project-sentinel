"""Pydantic schemas for AI investigation reports, evidence, and API responses."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

EvidenceQuality = Literal["GOOD", "PARTIAL", "INSUFFICIENT"]
ConfidenceLevel = Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT_EVIDENCE"]
ActionType = Literal["INVESTIGATE", "MONITOR", "MITIGATE"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]


class InvestigationAssessment(BaseModel):
    what_happened: str = Field(min_length=1)
    affected_service: str = Field(min_length=1)
    affected_component: str = Field(min_length=1)
    impact: str = Field(min_length=1)
    evidence_quality: EvidenceQuality


class InvestigationHypothesis(BaseModel):
    description: str = Field(min_length=1)
    confidence: ConfidenceLevel
    supporting_refs: list[str] = Field(default_factory=list)
    contradicting_refs: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    how_to_verify: str = Field(min_length=1)


class RecommendedAction(BaseModel):
    description: str = Field(min_length=1)
    type: ActionType
    risk_level: RiskLevel
    requires_approval: bool = True
    verification_steps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def enforce_mitigate_approval(self) -> "RecommendedAction":
        if self.type == "MITIGATE":
            self.requires_approval = True
        return self


class InvestigationReport(BaseModel):
    summary: str = Field(min_length=1)
    assessment: InvestigationAssessment
    hypotheses: list[InvestigationHypothesis] = Field(default_factory=list)
    alternative_explanations: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    recommended_actions: list[RecommendedAction] = Field(default_factory=list)
    overall_confidence: ConfidenceLevel


def validate_report_payload(
    raw_payload: dict[str, Any], allowed_refs: set[str]
) -> InvestigationReport:
    """Validate AI report structure, enums, approval rules, and cited evidence refs."""
    report = InvestigationReport.model_validate(raw_payload)
    unknown_refs: list[str] = []
    for hyp in report.hypotheses:
        for ref in (*hyp.supporting_refs, *hyp.contradicting_refs):
            if ref not in allowed_refs:
                unknown_refs.append(ref)
    if unknown_refs:
        raise ValueError(
            "Report cited unknown evidence reference(s): "
            + ", ".join(sorted(set(unknown_refs)))
        )
    return report


class InvestigationEvidenceOut(BaseModel):
    id: int
    investigation_id: int
    ref: str
    evidence_type: str
    source: str
    observed_at: datetime | None = None
    summary: str
    data: dict[str, Any]


class InvestigationEvidenceResponse(BaseModel):
    investigation_id: int
    items: list[InvestigationEvidenceOut]


class InvestigationOut(BaseModel):
    id: int
    incident_id: int
    provider: str
    model: str
    status: str
    trigger_type: str
    report: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: float | None = None


class InvestigationListResponse(BaseModel):
    items: list[InvestigationOut]
    total: int
    limit: int
    offset: int


class AIStatusResponse(BaseModel):
    enabled: bool
    configured: bool
    provider: str
    model: str
    auto_investigate: bool
    auto_investigate_delay_seconds: float
    active_investigations: int
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error_message: str | None = None
