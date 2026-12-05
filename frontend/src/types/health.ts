export interface RootInfoResponse {
  name: string;
  description: string;
  version: string;
  environment: string;
}

export interface LivenessResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface DatabaseHealthStatus {
  status: "healthy" | "unavailable";
  duration_ms: number;
}

export interface ReadinessResponse {
  status: "ready" | "unavailable";
  detail?: string;
  database: DatabaseHealthStatus;
  timestamp: string;
}

export type ComponentHealth = "healthy" | "unavailable" | "unknown" | "loading";

export interface SystemSnapshot {
  apiBaseUrl: string;
  backendStatus: "healthy" | "unreachable";
  databaseStatus: "healthy" | "unavailable" | "unknown";
  overallReadiness: "ready" | "degraded" | "unreachable";
  appName: string | null;
  appDescription: string | null;
  version: string | null;
  environment: string | null;
  databaseDurationMs: number | null;
  livenessCheckedAt: string | null;
  readinessCheckedAt: string | null;
  lastCheckedAt: string;
  errorMessage: string | null;
}
