import type {
  LivenessResponse,
  ReadinessResponse,
  RootInfoResponse,
  SystemSnapshot,
} from "../types/health";

const DEFAULT_API_BASE_URL = "http://localhost:8000";
const REQUEST_TIMEOUT_MS = 10000;

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  const raw =
    typeof configured === "string" && configured.trim().length > 0
      ? configured.trim()
      : DEFAULT_API_BASE_URL;
  const normalized =
    raw.startsWith("http://") || raw.startsWith("https://")
      ? raw
      : raw.startsWith("localhost") || raw.startsWith("127.0.0.1")
        ? `http://${raw}`
        : `https://${raw}`;
  return normalized.replace(/\/+$/, "");
}

async function fetchJsonWithTimeout<T>(
  url: string,
  expectedStatuses: number[],
): Promise<{ status: number; data: T }> {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });

    if (!expectedStatuses.includes(response.status)) {
      throw new Error(`Unexpected HTTP status ${response.status} from ${url}`);
    }

    const data = (await response.json()) as T;
    return { status: response.status, data };
  } finally {
    window.clearTimeout(timeoutId);
  }
}

export async function fetchSystemSnapshot(): Promise<SystemSnapshot> {
  const apiBaseUrl = getApiBaseUrl();
  const checkedAt = new Date().toISOString();

  try {
    const [rootResult, liveResult, readyResult] = await Promise.all([
      fetchJsonWithTimeout<RootInfoResponse>(`${apiBaseUrl}/`, [200]),
      fetchJsonWithTimeout<LivenessResponse>(`${apiBaseUrl}/api/v1/health/live`, [200]),
      fetchJsonWithTimeout<ReadinessResponse>(`${apiBaseUrl}/api/v1/health/ready`, [200, 503]),
    ]);

    const rootData = rootResult.data;
    const liveData = liveResult.data;
    const readyData = readyResult.data;

    const dbHealthy =
      readyResult.status === 200 &&
      readyData.status === "ready" &&
      readyData.database?.status === "healthy";

    return {
      apiBaseUrl,
      backendStatus: "healthy",
      databaseStatus: dbHealthy ? "healthy" : "unavailable",
      overallReadiness: dbHealthy ? "ready" : "degraded",
      appName: rootData.name ?? liveData.service,
      appDescription: rootData.description ?? null,
      version: rootData.version ?? liveData.version,
      environment: rootData.environment ?? liveData.environment,
      databaseDurationMs:
        typeof readyData.database?.duration_ms === "number"
          ? readyData.database.duration_ms
          : null,
      livenessCheckedAt: liveData.timestamp ?? checkedAt,
      readinessCheckedAt: readyData.timestamp ?? checkedAt,
      lastCheckedAt: checkedAt,
      errorMessage: dbHealthy
        ? null
        : readyData.detail || "PostgreSQL database is unavailable.",
    };
  } catch (error) {
    const reason =
      error instanceof DOMException && error.name === "AbortError"
        ? "Health request timed out after 10 seconds."
        : "Cannot connect to the Sentinel backend API.";

    return {
      apiBaseUrl,
      backendStatus: "unreachable",
      databaseStatus: "unknown",
      overallReadiness: "unreachable",
      appName: null,
      appDescription: null,
      version: null,
      environment: null,
      databaseDurationMs: null,
      livenessCheckedAt: null,
      readinessCheckedAt: null,
      lastCheckedAt: checkedAt,
      errorMessage: `Backend unreachable: ${reason}`,
    };
  }
}
