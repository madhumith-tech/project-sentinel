import type {
  ActiveFaultsResponse,
  CheckoutItemInput,
  CheckoutResponseWithTiming,
  CheckoutResultPayload,
  DemoShopHealthResponse,
  DemoShopStatusSnapshot,
  FaultListResponse,
  LiveTelemetryResponse,
  OrderListResponse,
  PaymentMethod,
  ProductListResponse,
} from "../types/demoShop";

const DEFAULT_DEMO_SHOP_URL = "http://localhost:8001";
const REQUEST_TIMEOUT_MS = 10_000;

function isLocalBrowserHost(): boolean {
  if (typeof window === "undefined") {
    return true;
  }
  const host = window.location.hostname.toLowerCase();
  return host === "" || host === "localhost" || host === "127.0.0.1" || host === "::1";
}

function isLocalhostAddress(url: string): boolean {
  return /^https?:\/\/(localhost|127\.0\.0\.1|\[?::1\]?)(:\d+)?(\/|$)/i.test(url);
}

function normalizeConfiguredUrl(raw: string): string {
  const normalized =
    raw.startsWith("http://") || raw.startsWith("https://")
      ? raw
      : raw.startsWith("localhost") || raw.startsWith("127.0.0.1")
        ? `http://${raw}`
        : `https://${raw}`;
  return normalized.replace(/\/+$/, "");
}

export function resolveDemoShopBaseConfig(): {
  url: string | null;
  displayTarget: string;
  configError: string | null;
} {
  const configured = import.meta.env.VITE_DEMO_SHOP_API_URL;
  const trimmed = typeof configured === "string" ? configured.trim() : "";

  if (trimmed.length > 0) {
    const resolved = normalizeConfiguredUrl(trimmed);
    if (!isLocalBrowserHost() && isLocalhostAddress(resolved)) {
      return {
        url: null,
        displayTarget: "Invalid production URL (localhost configured)",
        configError:
          "VITE_DEMO_SHOP_API_URL points to localhost in a deployed environment. Set your Render sentinel-demo-shop URL in Vercel Environment Variables and redeploy.",
      };
    }
    return { url: resolved, displayTarget: resolved, configError: null };
  }

  if (isLocalBrowserHost()) {
    return {
      url: DEFAULT_DEMO_SHOP_URL,
      displayTarget: DEFAULT_DEMO_SHOP_URL,
      configError: null,
    };
  }

  return {
    url: null,
    displayTarget: "Unconfigured (missing VITE_DEMO_SHOP_API_URL)",
    configError:
      "VITE_DEMO_SHOP_API_URL is not configured. Set your Render sentinel-demo-shop URL in Vercel Environment Variables and redeploy.",
  };
}

export function getDemoShopBaseUrl(): string {
  const { url, configError } = resolveDemoShopBaseConfig();
  if (!url) {
    throw new Error(configError ?? "VITE_DEMO_SHOP_API_URL is not configured.");
  }
  return url;
}

async function fetchWithTimeout(
  url: string,
  init?: RequestInit,
): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    return await fetch(url, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.headers ?? {}),
      },
      signal: controller.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(
        `Demo Shop request timed out (${getDemoShopBaseUrl()}).`,
      );
    }
    throw new Error(
      `Cannot reach Demo Shop at ${getDemoShopBaseUrl()}. Confirm sentinel-demo-shop is running and CORS allows this origin.`,
    );
  } finally {
    window.clearTimeout(timer);
  }
}

async function parseErrorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as {
      error?: { message?: string };
      detail?: string;
    };
    return body?.error?.message || body?.detail || fallback;
  } catch {
    return fallback;
  }
}

export async function fetchDemoShopHealth(): Promise<DemoShopStatusSnapshot> {
  const resolved = resolveDemoShopBaseConfig();
  const checkedAt = new Date().toISOString();

  if (!resolved.url) {
    return {
      apiBaseUrl: resolved.displayTarget,
      reachable: false,
      overallStatus: "unreachable",
      productApiStatus: "unreachable",
      paymentApiStatus: "unreachable",
      databaseStatus: "unknown",
      databaseLatencyMs: null,
      checkedAt,
      errorMessage: resolved.configError,
    };
  }

  const apiBaseUrl = resolved.url;

  try {
    const response = await fetchWithTimeout(`${apiBaseUrl}/api/v1/health`);
    if (response.status !== 200 && response.status !== 503) {
      throw new Error(`Unexpected HTTP status ${response.status}`);
    }
    const data = (await response.json()) as DemoShopHealthResponse;
    return {
      apiBaseUrl,
      reachable: true,
      overallStatus: data.status,
      productApiStatus: data.components.product_api.status,
      paymentApiStatus: data.components.payment_api.status,
      databaseStatus: data.components.database.status,
      databaseLatencyMs: data.components.database.latency_ms,
      checkedAt,
      errorMessage:
        data.status === "unavailable"
          ? "Demo Shop database reported unavailable."
          : null,
    };
  } catch (err) {
    const detail =
      err instanceof DOMException && err.name === "AbortError"
        ? "Demo Shop health request timed out."
        : "Cannot reach the Demo Shop service.";
    return {
      apiBaseUrl,
      reachable: false,
      overallStatus: "unreachable",
      productApiStatus: "unreachable",
      paymentApiStatus: "unreachable",
      databaseStatus: "unknown",
      databaseLatencyMs: null,
      checkedAt,
      errorMessage: `Demo Shop unreachable: ${detail}`,
    };
  }
}

export async function fetchProducts(params?: {
  q?: string;
  category?: string;
}): Promise<ProductListResponse> {
  const base = getDemoShopBaseUrl();
  const query = new URLSearchParams();
  if (params?.q && params.q.trim()) {
    query.set("q", params.q.trim());
  }
  if (params?.category && params.category.trim()) {
    query.set("category", params.category.trim());
  }
  const qs = query.toString();
  const response = await fetchWithTimeout(
    `${base}/api/v1/products${qs ? `?${qs}` : ""}`,
  );
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to load products (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
  return (await response.json()) as ProductListResponse;
}

export async function fetchOrders(
  limit = 10,
  offset = 0,
): Promise<OrderListResponse> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(
    `${base}/api/v1/orders?limit=${limit}&offset=${offset}`,
  );
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to load orders (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
  return (await response.json()) as OrderListResponse;
}

export async function fetchLiveTelemetry(
  windowSeconds = 60,
): Promise<LiveTelemetryResponse> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(
    `${base}/api/v1/telemetry/live?window_seconds=${windowSeconds}`,
  );
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to load live telemetry (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
  return (await response.json()) as LiveTelemetryResponse;
}

export async function submitCheckout(
  items: CheckoutItemInput[],
  paymentMethod: PaymentMethod,
): Promise<CheckoutResponseWithTiming> {
  const base = getDemoShopBaseUrl();
  const started = performance.now();

  const response = await fetchWithTimeout(`${base}/api/v1/checkout`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items, payment_method: paymentMethod }),
  });
  const roundTripMs = Math.round((performance.now() - started) * 100) / 100;

  if (response.status === 201 || response.status === 402) {
    const data = (await response.json()) as CheckoutResultPayload;
    return {
      ok: response.status === 201,
      httpStatus: response.status,
      roundTripMs,
      data,
      errorMessage:
        response.status === 402
          ? data.failure_reason || "Payment declined."
          : null,
    };
  }

  const errorMessage = await parseErrorMessage(
    response,
    `Checkout failed (HTTP ${response.status}).`,
  );
  return {
    ok: false,
    httpStatus: response.status,
    roundTripMs,
    data: null,
    errorMessage,
  };
}

export async function fetchFaults(): Promise<FaultListResponse> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(`${base}/api/v1/faults`);
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to load faults (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
  return (await response.json()) as FaultListResponse;
}

export async function fetchActiveFaults(): Promise<ActiveFaultsResponse> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(`${base}/api/v1/faults/active`);
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to load active faults (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
  return (await response.json()) as ActiveFaultsResponse;
}

export async function activateFault(
  faultId: string,
  config: Record<string, number>,
  durationSeconds: number,
): Promise<void> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(
    `${base}/api/v1/faults/${encodeURIComponent(faultId)}/activate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        config: Object.keys(config).length > 0 ? config : undefined,
        duration_seconds: durationSeconds,
      }),
    },
  );
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to activate ${faultId} (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
}

export async function deactivateFault(faultId: string): Promise<void> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(
    `${base}/api/v1/faults/${encodeURIComponent(faultId)}/deactivate`,
    { method: "POST" },
  );
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to deactivate ${faultId} (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
}

export async function resetAllFaults(): Promise<void> {
  const base = getDemoShopBaseUrl();
  const response = await fetchWithTimeout(`${base}/api/v1/faults/reset`, {
    method: "POST",
  });
  if (!response.ok) {
    const msg = await parseErrorMessage(
      response,
      `Failed to reset faults (HTTP ${response.status}).`,
    );
    throw new Error(msg);
  }
}
