import { getApiBaseUrl } from "./healthApi";
import type {
  IntelligenceOverviewResponse,
  OperationalInsightItem,
  OperationalInsightsListResponse,
  RecoveryEffectivenessResponse,
  ServiceSummaryResponse,
  SimilarIncidentsResponse,
} from "../types/intelligence";

const REQUEST_TIMEOUT_MS = 10_000;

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
        // Fallback to HTTP status
      }
      throw new Error(detail);
    }
    return (await response.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function fetchIntelligenceOverview(): Promise<IntelligenceOverviewResponse> {
  return fetchJson<IntelligenceOverviewResponse>(
    `${getApiBaseUrl()}/api/v1/intelligence/overview`,
  );
}

export async function fetchSimilarIncidents(
  incidentId: number,
): Promise<SimilarIncidentsResponse> {
  return fetchJson<SimilarIncidentsResponse>(
    `${getApiBaseUrl()}/api/v1/intelligence/incidents/${incidentId}/similar`,
  );
}

export async function fetchRecoveryEffectiveness(): Promise<RecoveryEffectivenessResponse> {
  return fetchJson<RecoveryEffectivenessResponse>(
    `${getApiBaseUrl()}/api/v1/intelligence/recovery-effectiveness`,
  );
}

export async function fetchServiceSummaries(): Promise<ServiceSummaryResponse> {
  return fetchJson<ServiceSummaryResponse>(
    `${getApiBaseUrl()}/api/v1/intelligence/services`,
  );
}

export async function fetchOperationalInsights(params?: {
  status?: string;
  limit?: number;
}): Promise<OperationalInsightsListResponse> {
  const q = new URLSearchParams({
    limit: String(params?.limit ?? 50),
  });
  if (params?.status) {
    q.set("status", params.status);
  }
  return fetchJson<OperationalInsightsListResponse>(
    `${getApiBaseUrl()}/api/v1/intelligence/insights?${q.toString()}`,
  );
}

export async function acknowledgeInsight(params: {
  insightId: number;
  actor: string;
  operatorToken: string;
}): Promise<OperationalInsightItem> {
  return fetchJson<OperationalInsightItem>(
    `${getApiBaseUrl()}/api/v1/intelligence/insights/${params.insightId}/acknowledge`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Operator-Token": params.operatorToken,
      },
      body: JSON.stringify({ actor: params.actor }),
    },
  );
}

export async function dismissInsight(params: {
  insightId: number;
  actor: string;
  reason?: string;
  operatorToken: string;
}): Promise<OperationalInsightItem> {
  return fetchJson<OperationalInsightItem>(
    `${getApiBaseUrl()}/api/v1/intelligence/insights/${params.insightId}/dismiss`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Operator-Token": params.operatorToken,
      },
      body: JSON.stringify({
        actor: params.actor,
        reason: params.reason?.trim() || undefined,
      }),
    },
  );
}
