import { getApiBaseUrl } from "./healthApi";
import type {
  AIStatusResponse,
  Investigation,
  InvestigationEvidenceResponse,
  InvestigationListResponse,
} from "../types/investigation";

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

export async function triggerIncidentInvestigation(
  incidentId: number,
): Promise<Investigation> {
  return fetchJson<Investigation>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/investigate`,
    { method: "POST" },
  );
}

export async function fetchIncidentInvestigations(
  incidentId: number,
): Promise<Investigation[]> {
  return fetchJson<Investigation[]>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/investigations`,
  );
}

export async function fetchInvestigations(params?: {
  limit?: number;
  offset?: number;
}): Promise<InvestigationListResponse> {
  const query = new URLSearchParams({
    limit: String(params?.limit ?? 20),
    offset: String(params?.offset ?? 0),
  });
  return fetchJson<InvestigationListResponse>(
    `${getApiBaseUrl()}/api/v1/investigations?${query.toString()}`,
  );
}

export async function fetchInvestigation(
  investigationId: number,
): Promise<Investigation> {
  return fetchJson<Investigation>(
    `${getApiBaseUrl()}/api/v1/investigations/${investigationId}`,
  );
}

export async function fetchInvestigationEvidence(
  investigationId: number,
): Promise<InvestigationEvidenceResponse> {
  return fetchJson<InvestigationEvidenceResponse>(
    `${getApiBaseUrl()}/api/v1/investigations/${investigationId}/evidence`,
  );
}

export async function fetchAIStatus(): Promise<AIStatusResponse> {
  return fetchJson<AIStatusResponse>(`${getApiBaseUrl()}/api/v1/ai/status`);
}
