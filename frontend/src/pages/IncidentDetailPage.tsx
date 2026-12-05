import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ControlledRecoveryPanel } from "../components/ControlledRecoveryPanel";
import { IncidentJourneyPanel } from "../components/IncidentJourneyPanel";
import { RecoveryVerificationPanel } from "../components/RecoveryVerificationPanel";
import { SimilarIncidentsPanel } from "../components/SimilarIncidentsPanel";
import {
  fetchAIStatus,
  fetchIncidentInvestigations,
  fetchInvestigationEvidence,
  triggerIncidentInvestigation,
} from "../services/investigationApi";
import {
  acknowledgeIncident,
  fetchIncidentDetail,
  fetchIncidentEvidence,
  fetchIncidentTimeline,
  getRefreshIntervalMs,
} from "../services/monitoringApi";
import type { Investigation } from "../types/investigation";

function statusBadgeClass(status: Investigation["status"]): string {
  switch (status) {
    case "COMPLETED":
      return "status-healthy";
    case "FAILED":
      return "status-unavailable";
    case "RUNNING":
    case "QUEUED":
      return "status-loading";
    default:
      return "status-unknown";
  }
}

export function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const incidentId = Number(id);
  const queryClient = useQueryClient();
  const refreshMs = getRefreshIntervalMs();

  const [selectedInvestigationId, setSelectedInvestigationId] = useState<
    number | null
  >(null);
  const [expandedRefs, setExpandedRefs] = useState<Record<string, boolean>>({});
  const [highlightedRef, setHighlightedRef] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: ["incident", incidentId],
    queryFn: () => fetchIncidentDetail(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const timelineQuery = useQuery({
    queryKey: ["incident-timeline", incidentId],
    queryFn: () => fetchIncidentTimeline(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const evidenceQuery = useQuery({
    queryKey: ["incident-evidence", incidentId],
    queryFn: () => fetchIncidentEvidence(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: refreshMs,
  });

  const aiStatusQuery = useQuery({
    queryKey: ["ai-status"],
    queryFn: fetchAIStatus,
    staleTime: 30_000,
  });

  const investigationsQuery = useQuery({
    queryKey: ["incident-investigations", incidentId],
    queryFn: () => fetchIncidentInvestigations(incidentId),
    enabled: Number.isFinite(incidentId) && incidentId > 0,
    refetchInterval: (query) => {
      const items = query.state.data;
      const hasActive =
        Array.isArray(items) &&
        items.some((inv) => inv.status === "QUEUED" || inv.status === "RUNNING");
      return hasActive ? 2000 : refreshMs;
    },
  });

  const investigations = Array.isArray(investigationsQuery.data)
    ? investigationsQuery.data
    : [];
  const activeInvestigation = investigations.find(
    (inv) => inv.status === "QUEUED" || inv.status === "RUNNING",
  );
  const selectedInvestigation =
    investigations.find((inv) => inv.id === selectedInvestigationId) ??
    investigations[0] ??
    null;

  const invEvidenceQuery = useQuery({
    queryKey: ["investigation-evidence", selectedInvestigation?.id],
    queryFn: () => fetchInvestigationEvidence(selectedInvestigation!.id),
    enabled: selectedInvestigation !== null,
  });

  const ackMutation = useMutation({
    mutationFn: () => acknowledgeIncident(incidentId, "operator"),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["incident", incidentId] });
      void queryClient.invalidateQueries({
        queryKey: ["incident-timeline", incidentId],
      });
      void queryClient.invalidateQueries({ queryKey: ["incidents"] });
    },
  });

  const investigateMutation = useMutation({
    mutationFn: () => triggerIncidentInvestigation(incidentId),
    onSuccess: (created) => {
      setSelectedInvestigationId(created.id);
      void queryClient.invalidateQueries({
        queryKey: ["incident-investigations", incidentId],
      });
      void queryClient.invalidateQueries({ queryKey: ["ai-status"] });
    },
  });

  const handleEvidenceRefClick = (ref: string) => {
    setExpandedRefs((prev) => ({ ...prev, [ref]: true }));
    setHighlightedRef(ref);
    const el = document.getElementById(`inv-evidence-${ref}`);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  if (!Number.isFinite(incidentId) || incidentId <= 0) {
    return (
      <main className="dashboard-main">
        <div className="alert-banner" role="alert">
          <div>
            <strong>Invalid Incident ID</strong>
            <span>
              Incident identifier <code>{id}</code> is not valid.{" "}
              <Link to="/incidents">Back to Incidents</Link>
            </span>
          </div>
        </div>
      </main>
    );
  }

  if (detailQuery.isLoading) {
    return (
      <main className="dashboard-main">
        <div className="empty-panel">Loading incident #{id}...</div>
      </main>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <main className="dashboard-main">
        <div className="alert-banner" role="alert">
          <div>
            <strong>Incident Unavailable</strong>
            <span>
              {detailQuery.error instanceof Error
                ? detailQuery.error.message
                : "Could not load incident details."}
            </span>
          </div>
        </div>
      </main>
    );
  }

  const incident = detailQuery.data;
  const canAcknowledge = incident.status === "OPEN";
  const hasAnyInvestigation = investigations.length > 0;
  const isFallback = selectedInvestigation?.provider === "local_fallback";

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <Link to="/incidents" className="auto-refresh-note">
            ← Back to Incidents
          </Link>
          <h2 className="brand-title" style={{ marginTop: "0.35rem" }}>
            #{incident.id} · {incident.title}
          </h2>
          <p className="page-subtitle">{incident.description}</p>
        </div>

        <button
          type="button"
          className="refresh-button"
          disabled={!canAcknowledge || ackMutation.isPending}
          onClick={() => ackMutation.mutate()}
        >
          {ackMutation.isPending
            ? "Acknowledging..."
            : incident.status === "OPEN"
              ? "Acknowledge"
              : incident.status === "ACKNOWLEDGED"
                ? "Acknowledged"
                : "Resolved"}
        </button>
      </div>

      {ackMutation.isError && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Acknowledge Failed</strong>
            <span>
              {ackMutation.error instanceof Error
                ? ackMutation.error.message
                : "Failed to acknowledge incident."}
            </span>
          </div>
        </div>
      )}

      <div className="monitor-panel">
        <div className="monitor-row">
          <span className="monitor-label">Status &amp; Severity</span>
          <span className="monitor-endpoint">
            {incident.status} · {incident.severity}
          </span>
          <span className="monitor-metric">Rule {incident.rule_id}</span>
        </div>
        <div className="monitor-row">
          <span className="monitor-label">Service / Component</span>
          <span className="monitor-endpoint">
            {incident.affected_service} / {incident.affected_component}
          </span>
          <span className="monitor-metric">
            Peak: {incident.peak_value !== null ? incident.peak_value : "—"}
          </span>
        </div>
        <div className="monitor-row">
          <span className="monitor-label">Lifecycle Timestamps</span>
          <span className="monitor-endpoint">
            Started: {new Date(incident.started_at).toLocaleString()} · Last observed:{" "}
            {new Date(incident.last_observed_at).toLocaleString()}
          </span>
          <span className="monitor-metric">
            {incident.resolved_at
              ? `Resolved: ${new Date(incident.resolved_at).toLocaleString()}`
              : incident.acknowledged_at
                ? `Ack by ${incident.acknowledged_by}`
                : "Active"}
          </span>
        </div>
      </div>

      <IncidentJourneyPanel
        incidentId={incident.id}
        incidentStatus={incident.status}
        refreshMs={refreshMs}
      />

      <section aria-labelledby="ai-investigation-heading">
        <div className="section-header">
          <div>
            <h3 id="ai-investigation-heading" className="section-title">
              AI Investigation
            </h3>
            <p className="page-subtitle">
              AI-generated hypothesis, not a confirmed root cause
            </p>
          </div>
          <div className="controls-bar">
            {aiStatusQuery.data && (
              <span className="meta-pill">
                Active provider:{" "}
                <strong>
                  {aiStatusQuery.data.provider}
                  {aiStatusQuery.data.provider === "local_fallback"
                    ? " (not AI)"
                    : ""}{" "}
                  ({aiStatusQuery.data.model})
                </strong>
              </span>
            )}
            <button
              type="button"
              className="refresh-button"
              disabled={
                Boolean(activeInvestigation) || investigateMutation.isPending
              }
              onClick={() => investigateMutation.mutate()}
            >
              {investigateMutation.isPending
                ? "Queuing..."
                : activeInvestigation
                  ? `${activeInvestigation.status}...`
                  : hasAnyInvestigation
                    ? "Re-investigate"
                    : "Investigate"}
            </button>
          </div>
        </div>

        {investigateMutation.isError && (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Investigation Trigger Failed</strong>
              <span>
                {investigateMutation.error instanceof Error
                  ? investigateMutation.error.message
                  : "Could not start investigation."}
              </span>
            </div>
          </div>
        )}

        {investigationsQuery.isLoading ? (
          <div className="empty-panel">Loading investigation status...</div>
        ) : investigationsQuery.isError ? (
          <div className="alert-banner" role="alert">
            <div>
              <strong>Investigation Service Unavailable</strong>
              <span>
                {investigationsQuery.error instanceof Error
                  ? investigationsQuery.error.message
                  : "Could not load investigations."}
              </span>
            </div>
          </div>
        ) : !selectedInvestigation ? (
          <div className="empty-panel">
            No investigation has run for this incident yet. Click{" "}
            <strong>Investigate</strong> to collect sanitised evidence and generate an
            analysis.
          </div>
        ) : (
          <div className="ai-panel">
            <div className="ai-header-bar">
              <div className="header-meta">
                <span
                  className={`status-badge ${statusBadgeClass(selectedInvestigation.status)}`}
                >
                  {selectedInvestigation.status}
                </span>
                <span className="meta-pill">
                  Provider: <strong>{selectedInvestigation.provider}</strong>
                </span>
                <span className="meta-pill">
                  Model: <strong>{selectedInvestigation.model}</strong>
                </span>
                <span className="meta-pill">
                  Trigger: <strong>{selectedInvestigation.trigger_type}</strong>
                </span>
                {selectedInvestigation.duration_ms !== null && (
                  <span className="meta-pill">
                    Duration:{" "}
                    <strong>{selectedInvestigation.duration_ms.toFixed(0)} ms</strong>
                  </span>
                )}
              </div>
              {isFallback && (
                <span className="status-badge status-unknown">
                  Local fallback (not AI)
                </span>
              )}
            </div>

            {selectedInvestigation.status === "QUEUED" && (
              <div className="empty-panel">
                Investigation #{selectedInvestigation.id} is queued and waiting for a
                worker slot...
              </div>
            )}

            {selectedInvestigation.status === "RUNNING" && (
              <div className="empty-panel">
                Investigation #{selectedInvestigation.id} is currently analyzing
                evidence...
              </div>
            )}

            {selectedInvestigation.status === "FAILED" && (
              <div className="alert-banner" role="alert">
                <div>
                  <strong>
                    Investigation Failed ({selectedInvestigation.error_code ?? "ERROR"})
                  </strong>
                  <span>
                    {selectedInvestigation.error_message ??
                      "Investigation did not complete."}
                  </span>
                </div>
              </div>
            )}

            {selectedInvestigation.status === "COMPLETED" &&
              selectedInvestigation.report && (
                <div className="ai-report-body">
                  <div className="status-card">
                    <div className="status-card-top">
                      <h4 className="fault-card-title">Executive Summary</h4>
                      <span className="status-badge status-loading">
                        Confidence: {selectedInvestigation.report.overall_confidence}
                      </span>
                    </div>
                    <p className="status-card-detail" style={{ color: "var(--text-primary)" }}>
                      {selectedInvestigation.report.summary}
                    </p>
                    <div className="fault-meta-line">
                      Assessment: {selectedInvestigation.report.assessment.what_happened}{" "}
                      · Impact: {selectedInvestigation.report.assessment.impact} ·
                      Evidence Quality:{" "}
                      <code>
                        {selectedInvestigation.report.assessment.evidence_quality}
                      </code>
                    </div>
                  </div>

                  <div className="status-card">
                    <h4 className="fault-card-title">
                      Hypotheses ({selectedInvestigation.report.hypotheses.length})
                    </h4>
                    {selectedInvestigation.report.hypotheses.length === 0 ? (
                      <p className="status-card-detail">
                        No root-cause hypotheses produced.
                      </p>
                    ) : (
                      <div className="evidence-list">
                        {selectedInvestigation.report.hypotheses.map((hyp, idx) => (
                          <div key={idx} className="ai-subcard">
                            <div className="status-card-top">
                              <strong>{hyp.description}</strong>
                              <span className="status-badge status-unknown">
                                {hyp.confidence}
                              </span>
                            </div>
                            <p className="status-card-detail">{hyp.explanation}</p>
                            <div className="fault-meta-line">
                              Verify: {hyp.how_to_verify}
                            </div>
                            <div className="ref-chip-row">
                              {hyp.supporting_refs.map((ref) => (
                                <button
                                  key={`sup-${ref}`}
                                  type="button"
                                  className="ref-chip"
                                  onClick={() => handleEvidenceRefClick(ref)}
                                >
                                  Supporting: {ref}
                                </button>
                              ))}
                              {hyp.contradicting_refs.map((ref) => (
                                <button
                                  key={`con-${ref}`}
                                  type="button"
                                  className="ref-chip ref-chip-warn"
                                  onClick={() => handleEvidenceRefClick(ref)}
                                >
                                  Contradicting: {ref}
                                </button>
                              ))}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="overview-grid" style={{ gridTemplateColumns: "repeat(2, minmax(0, 1fr))" }}>
                    <div className="status-card">
                      <h4 className="fault-card-title">Missing Evidence</h4>
                      {selectedInvestigation.report.missing_evidence.length === 0 ? (
                        <p className="status-card-detail">None reported.</p>
                      ) : (
                        <ul className="ai-bullet-list">
                          {selectedInvestigation.report.missing_evidence.map((m, i) => (
                            <li key={i}>{m}</li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div className="status-card">
                      <h4 className="fault-card-title">Alternative Explanations</h4>
                      {selectedInvestigation.report.alternative_explanations.length ===
                      0 ? (
                        <p className="status-card-detail">None reported.</p>
                      ) : (
                        <ul className="ai-bullet-list">
                          {selectedInvestigation.report.alternative_explanations.map(
                            (alt, i) => (
                              <li key={i}>{alt}</li>
                            ),
                          )}
                        </ul>
                      )}
                    </div>
                  </div>

                  <div className="status-card">
                    <h4 className="fault-card-title">
                      Recommended Actions (Read-Only Advisory)
                    </h4>
                    {selectedInvestigation.report.recommended_actions.length === 0 ? (
                      <p className="status-card-detail">No actions recommended.</p>
                    ) : (
                      <div className="evidence-list">
                        {selectedInvestigation.report.recommended_actions.map(
                          (act, idx) => (
                            <div key={idx} className="ai-subcard">
                              <div className="status-card-top">
                                <strong>{act.description}</strong>
                                <div className="header-meta">
                                  <span className="meta-pill">
                                    Type: <strong>{act.type}</strong>
                                  </span>
                                  <span className="meta-pill">
                                    Risk: <strong>{act.risk_level}</strong>
                                  </span>
                                  {act.requires_approval && (
                                    <span className="status-badge status-unknown">
                                      Requires Approval
                                    </span>
                                  )}
                                </div>
                              </div>
                              {act.verification_steps.length > 0 && (
                                <ul className="ai-bullet-list">
                                  {act.verification_steps.map((step, sIdx) => (
                                    <li key={sIdx}>{step}</li>
                                  ))}
                                </ul>
                              )}
                            </div>
                          ),
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}

            <div className="status-card">
              <h4 className="fault-card-title">
                Investigation Evidence ({invEvidenceQuery.data?.items?.length ?? 0})
              </h4>
              {invEvidenceQuery.isLoading ? (
                <p className="status-card-detail">Loading investigation evidence...</p>
              ) : (
                <div className="evidence-list">
                  {(invEvidenceQuery.data?.items ?? []).map((item) => {
                    const isExpanded = Boolean(expandedRefs[item.ref]);
                    const isHighlighted = highlightedRef === item.ref;
                    return (
                      <div
                        key={item.id}
                        id={`inv-evidence-${item.ref}`}
                        className={`ai-subcard ${
                          isHighlighted ? "ai-subcard-highlighted" : ""
                        }`}
                      >
                        <div className="status-card-top">
                          <div>
                            <code>{item.ref}</code> · <strong>{item.evidence_type}</strong>{" "}
                            <span className="auto-refresh-note">({item.source})</span>
                          </div>
                          <button
                            type="button"
                            className="secondary-button"
                            onClick={() =>
                              setExpandedRefs((prev) => ({
                                ...prev,
                                [item.ref]: !prev[item.ref],
                              }))
                            }
                          >
                            {isExpanded ? "Hide JSON" : "Inspect JSON"}
                          </button>
                        </div>
                        <p className="status-card-detail">{item.summary}</p>
                        {isExpanded && (
                          <pre className="evidence-json">
                            {JSON.stringify(item.data, null, 2)}
                          </pre>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {investigations.length > 1 && (
              <div className="status-card">
                <h4 className="fault-card-title">
                  Investigation History ({investigations.length})
                </h4>
                <div className="monitor-panel">
                  {investigations.map((inv) => (
                    <div key={inv.id} className="monitor-row">
                      <span className="monitor-label">
                        #{inv.id} · {inv.status} ({inv.trigger_type})
                      </span>
                      <span className="monitor-endpoint">
                        {inv.provider} / {inv.model}
                      </span>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => setSelectedInvestigationId(inv.id)}
                      >
                        {selectedInvestigation.id === inv.id ? "Viewing" : "View"}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </section>

      <div className="recovery-split-grid">
        <ControlledRecoveryPanel
          incidentId={incident.id}
          incidentStatus={incident.status}
          hasCompletedInvestigation={investigations.some(
            (inv) => inv.status === "COMPLETED",
          )}
          refreshMs={refreshMs}
        />
        <RecoveryVerificationPanel
          incidentId={incident.id}
          refreshMs={refreshMs}
        />
      </div>

      <SimilarIncidentsPanel incidentId={incident.id} />

      <section aria-labelledby="timeline-heading">
        <div className="section-header">
          <h3 id="timeline-heading" className="section-title">
            Timeline
          </h3>
        </div>
        {timelineQuery.isLoading ? (
          <div className="empty-panel">Loading timeline...</div>
        ) : (
          <div className="monitor-panel">
            {(timelineQuery.data?.events ?? []).map((ev) => (
              <div key={ev.id} className="monitor-row">
                <span className="monitor-label">{ev.event_type}</span>
                <span className="monitor-endpoint">{ev.message}</span>
                <span className="monitor-metric">
                  {new Date(ev.occurred_at).toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section aria-labelledby="evidence-heading">
        <div className="section-header">
          <h3 id="evidence-heading" className="section-title">
            Captured Evidence
          </h3>
        </div>
        {evidenceQuery.isLoading ? (
          <div className="empty-panel">Loading evidence...</div>
        ) : (
          <div className="evidence-list">
            {(evidenceQuery.data?.items ?? []).map((item) => {
              const observed = item.data?.observed_value;
              const threshold = item.data?.threshold;
              return (
                <article key={item.id} className="status-card">
                  <div className="status-card-top">
                    <h4 className="fault-card-title">
                      <code>{item.evidence_ref}</code> · {item.kind}
                    </h4>
                    <span
                      className={`status-badge ${
                        item.is_current ? "status-healthy" : "status-unknown"
                      }`}
                    >
                      {item.is_current ? "current" : "historical"}
                    </span>
                  </div>
                  <p className="status-card-detail">{item.summary}</p>
                  {(observed !== undefined || threshold !== undefined) && (
                    <div className="fault-meta-line">
                      Observed: <code>{String(observed ?? "—")}</code> vs Threshold:{" "}
                      <code>{String(threshold ?? "—")}</code>
                    </div>
                  )}
                  <pre className="evidence-json">
                    {JSON.stringify(item.data, null, 2)}
                  </pre>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </main>
  );
}
