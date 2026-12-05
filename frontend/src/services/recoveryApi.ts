import { getApiBaseUrl } from "./healthApi";
import type {
  RecoveryExecution,
  RecoveryModeResponse,
  RecoveryPlan,
  RecoveryStatusResponse,
} from "../types/recovery";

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

export async function fetchRecoveryStatus(): Promise<RecoveryStatusResponse> {
  return fetchJson<RecoveryStatusResponse>(
    `${getApiBaseUrl()}/api/v1/recovery/status`,
  );
}

export async function fetchIncidentRecoveryPlans(
  incidentId: number,
): Promise<RecoveryPlan[]> {
  return fetchJson<RecoveryPlan[]>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/recovery-plans`,
  );
}

export async function generateRecoveryPlan(
  incidentId: number,
): Promise<RecoveryPlan> {
  return fetchJson<RecoveryPlan>(
    `${getApiBaseUrl()}/api/v1/incidents/${incidentId}/recovery-plans`,
    { method: "POST" },
  );
}

export async function approveRecoveryPlan(params: {
  planId: number;
  actor: string;
  reason?: string;
  operatorToken: string;
}): Promise<RecoveryPlan> {
  return fetchJson<RecoveryPlan>(
    `${getApiBaseUrl()}/api/v1/recovery-plans/${params.planId}/approve`,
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

export async function rejectRecoveryPlan(params: {
  planId: number;
  actor: string;
  reason: string;
  operatorToken: string;
}): Promise<RecoveryPlan> {
  return fetchJson<RecoveryPlan>(
    `${getApiBaseUrl()}/api/v1/recovery-plans/${params.planId}/reject`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Operator-Token": params.operatorToken,
      },
      body: JSON.stringify({
        actor: params.actor,
        reason: params.reason,
      }),
    },
  );
}

export async function executeRecoveryPlan(params: {
  planId: number;
  actor: string;
  operatorToken: string;
}): Promise<RecoveryExecution> {
  return fetchJson<RecoveryExecution>(
    `${getApiBaseUrl()}/api/v1/recovery-plans/${params.planId}/execute`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Operator-Token": params.operatorToken,
      },
      body: JSON.stringify({
        actor: params.actor,
      }),
    },
  );
}

export async function setRecoveryAutonomousMode(params: {
  autonomousEnabled: boolean;
  actor: string;
  operatorToken: string;
}): Promise<RecoveryModeResponse> {
  return fetchJson<RecoveryModeResponse>(
    `${getApiBaseUrl()}/api/v1/recovery/mode`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Operator-Token": params.operatorToken,
      },
      body: JSON.stringify({
        autonomous_enabled: params.autonomousEnabled,
        actor: params.actor,
      }),
    },
  );
}
