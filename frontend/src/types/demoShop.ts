export type DemoShopComponentState = "ok" | "degraded" | "unavailable" | "unreachable";

export interface DemoShopHealthResponse {
  status: "ok" | "degraded" | "unavailable";
  service: string;
  version: string;
  environment: string;
  components: {
    product_api: { status: "ok" | "degraded" | "unavailable" };
    payment_api: { status: "ok" | "degraded" | "unavailable" };
    database: { status: "ok" | "degraded" | "unavailable"; latency_ms: number };
  };
  timestamp: string;
}

export interface DemoShopStatusSnapshot {
  apiBaseUrl: string;
  reachable: boolean;
  overallStatus: DemoShopComponentState;
  productApiStatus: DemoShopComponentState;
  paymentApiStatus: DemoShopComponentState;
  databaseStatus: "ok" | "degraded" | "unavailable" | "unknown";
  databaseLatencyMs: number | null;
  checkedAt: string;
  errorMessage: string | null;
}

export interface Product {
  id: number;
  sku: string;
  name: string;
  description: string;
  price: string;
  stock_quantity: number;
  category: string;
  availability: "in_stock" | "low_stock" | "out_of_stock";
}

export interface ProductListResponse {
  items: Product[];
  total: number;
  categories?: string[];
}

export interface OrderDetailPayload {
  id: number;
  status: "PAID" | "PAYMENT_FAILED";
  total_amount: string;
  payment_method: string | null;
  payment_status: string | null;
  failure_reason: string | null;
  items: OrderItemSummary[];
  created_at: string;
}

export interface OrderListResponse {
  items: OrderDetailPayload[];
  total: number;
  limit: number;
  offset: number;
}

export interface LiveTelemetryResponse {
  timestamp: string;
  window_seconds: number;
  total_requests: number;
  throughput_rps: number;
  error_4xx_rate: number;
  error_5xx_rate: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  p99_latency_ms: number;
  db_avg_latency_ms: number;
  db_max_latency_ms: number;
  db_pool: {
    size: number | null;
    checked_out: number | null;
    overflow: number | null;
    utilization_ratio: number | null;
  };
  host: {
    cpu_percent: number | null;
    memory_percent: number | null;
    memory_available_mb: number | null;
    source: string;
  };
  services: Record<string, Record<string, number>>;
}

export type PaymentMethod = "test_card_ok" | "test_card_declined";

export interface CheckoutItemInput {
  product_id: number;
  quantity: number;
}

export interface OrderItemSummary {
  product_id: number;
  sku?: string | null;
  name?: string | null;
  quantity: number;
  unit_price: string;
  line_total: string;
}

export interface CheckoutResultPayload {
  order_id: number;
  status: "PAID" | "PAYMENT_FAILED";
  total_amount: string;
  payment_method: PaymentMethod;
  payment_status: "SUCCEEDED" | "FAILED";
  failure_reason?: string | null;
  processing_ms: number;
  items: OrderItemSummary[];
  created_at: string;
}

export interface CheckoutResponseWithTiming {
  ok: boolean;
  httpStatus: number;
  roundTripMs: number;
  data: CheckoutResultPayload | null;
  errorMessage: string | null;
}

export interface FaultParameterBounds {
  min: number;
  max: number;
  default: number;
}

export interface FaultState {
  id: string;
  name: string;
  description: string;
  severity?: string;
  affected_component?: string;
  affected_endpoints?: string[];
  enabled: boolean;
  config: Record<string, number>;
  default_config: Record<string, number>;
  parameter_bounds: Record<string, FaultParameterBounds>;
  activated_at: string | null;
  expires_at: string | null;
}

export interface FaultAuditEntry {
  fault_id: string;
  action: string;
  config: Record<string, number>;
  duration_seconds: number | null;
  timestamp: string;
}

export interface FaultListResponse {
  server_time: string;
  environment: string;
  fault_injection_enabled: boolean;
  max_duration_seconds: number;
  default_duration_seconds: number;
  faults: FaultState[];
  audit_history: FaultAuditEntry[];
}

export interface ActiveFaultsResponse {
  server_time: string;
  environment: string;
  fault_injection_enabled: boolean;
  active_faults: FaultState[];
}
