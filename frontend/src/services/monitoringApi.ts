import { getApiBaseUrl } from "./healthApi";
import type {
  IncidentDetail,
  IncidentEvidenceResponse,
  IncidentJourneyResponse,
  IncidentListResponse,
  IncidentTimelineResponse,
  MetricHistoryResponse,
  MonitoringConfigResponse,
  MonitoringOverviewResponse,
} from "../types/monitoring";

const DEFAULT_REFRESH_INTERVAL_MS = 5000;
const REQUEST_TIMEOUT_MS = 10_000;

export function getRefreshIntervalMs(): number {
  const raw = import.meta.env.VITE_REFRESH_INTERVAL_MS;
  const parsed = typeof raw === "string" ? Number.parseInt(raw, 10) : Number.NaN;
  if (Number.isFinite(parsed) && parsed >= 1000) {
    return parsed;
  }
  return DEFAULT_REFRESH_INTERVAL_MS;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.headers ?? {}),
      },
      signal: controller.signal,
    });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const body = (await response.json()) as { detail?: string };
        if (body?.detail) {
          detail = body.detail;
        }
      } catch {
        // Use HTTP status fallback
      }
      throw new Error(detail);
    }
    return (await response.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function fetchMonitoringOverview(): Promise<MonitoringOverviewResponse> {
  return fetchJson<MonitoringOverviewResponse>(
    `${getApiBaseUrl()}/api/v1/monitoring/overview`,
  );
}

export async function fetchMonitoringConfig(): Promise<MonitoringConfigResponse> {
  return fetchJson<MonitoringConfigResponse>(
    `${getApiBaseUrl()}/api/v1/monitoring/config`,
  );
}

export async function fetchMetricHistory(params: {
  metric: string;
  service?: string;
  component?: string;
  from: string;
  to: string;
  max_points?: number;
}): Promise<MetricHistoryResponse> {
  const query = new URLSearchParams({
    metric: params.metric,
    from: params.from,
    to: params.to,
    max_points: String(params.max_points ?? 300),
  });
  if (params.service) {
    query.set("service", params.service);
  }
  if (params.component) {
    query.set("component", params.component);
  }
  return fetchJson<MetricHistoryResponse>(
    `${getApiBaseUrl()}/api/v1/monitoring/metrics/history?${query.toString()}`,
  );
}

export async function fetchIncidents(params: {
  status?: string;
  severity?: string;
  service?: string;
  limit?: number;
  offset?: number;
}): Promise<IncidentListResponse> {
  const query = new URLSearchParams({
    limit: String(params.limit ?? 20),
    offset: String(params.offset ?? 0),
  });
  if (params.status) {
    query.set("status", params.status);
  }
  if (params.severity) {
    query.set("severity", params.severity);
  }
  if (params.service) {
    query.set("service", params.service);
  }
  return fetchJson<IncidentListResponse>(
    `${getApiBaseUrl()}/api/v1/incidents?${query.toString()}`,
  );
}

export async function fetchIncidentDetail(
  incidentId: number,
): Promise<IncidentDetail> {
  return fetchJson<IncidentDetail>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}`,
  );
}

export async function fetchIncidentTimeline(
  incidentId: number,
): Promise<IncidentTimelineResponse> {
  return fetchJson<IncidentTimelineResponse>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/timeline`,
  );
}

export async function fetchIncidentEvidence(
  incidentId: number,
): Promise<IncidentEvidenceResponse> {
  return fetchJson<IncidentEvidenceResponse>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/evidence`,
  );
}

export async function fetchIncidentJourney(
  incidentId: number,
): Promise<IncidentJourneyResponse> {
  return fetchJson<IncidentJourneyResponse>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/journey`,
  );
}

export async function acknowledgeIncident(
  incidentId: number,
  acknowledgedBy = "operator",
): Promise<IncidentDetail> {
  return fetchJson<IncidentDetail>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/acknowledge`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ acknowledged_by: acknowledgedBy }),
    },
  );
}
