import { getApiBaseUrl } from "./healthApi";
import type {
  IncidentVerificationDetail,
  RecoveryVerificationRun,
} from "../types/recoveryVerification";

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
        // Fallback to HTTP status text
      }
      throw new Error(detail);
    }
    return (await response.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function fetchIncidentVerification(
  incidentId: number,
): Promise<IncidentVerificationDetail> {
  return fetchJson<IncidentVerificationDetail>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/verification`,
  );
}

export async function retryExecutionVerification(params: {
  executionId: number;
  actor: string;
  reason?: string;
  operatorToken: string;
}): Promise<RecoveryVerificationRun> {
  return fetchJson<RecoveryVerificationRun>(
    `${getApiBaseUrl()}/api/v1/recovery-executions/${params.executionId}/verification/retry`,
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
