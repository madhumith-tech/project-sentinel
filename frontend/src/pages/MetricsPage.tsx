import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  fetchMetricHistory,
  fetchMonitoringConfig,
  getRefreshIntervalMs,
} from "../services/monitoringApi";
import type { MetricHistoryPoint } from "../types/monitoring";

type TimeRangeKey = "15m" | "1h" | "6h";

const RANGE_MINUTES: Record<TimeRangeKey, number> = {
  "15m": 15,
  "1h": 60,
  "6h": 360,
};

function mergeSeries(
  primary: MetricHistoryPoint[] | undefined,
  secondary: MetricHistoryPoint[] | undefined,
  transform?: (v: number) => number,
): Array<{ time: string; primary: number | null; secondary: number | null }> {
  const byTs = new Map<
    string,
    { time: string; primary: number | null; secondary: number | null }
  >();

  for (const pt of primary ?? []) {
    const label = new Date(pt.timestamp).toLocaleTimeString();
    byTs.set(pt.timestamp, {
      time: label,
      primary:
        pt.value !== null ? (transform ? transform(pt.value) : pt.value) : null,
      secondary: null,
    });
  }
  for (const pt of secondary ?? []) {
    const label = new Date(pt.timestamp).toLocaleTimeString();
    const existing = byTs.get(pt.timestamp) ?? {
      time: label,
      primary: null,
      secondary: null,
    };
    existing.secondary =
      pt.value !== null ? (transform ? transform(pt.value) : pt.value) : null;
    byTs.set(pt.timestamp, existing);
  }

  return Array.from(byTs.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, v]) => v);
}

export function MetricsPage() {
  const [range, setRange] = useState<TimeRangeKey>("15m");
  const refreshMs = getRefreshIntervalMs();

  const { data: config } = useQuery({
    queryKey: ["monitoring-config"],
    queryFn: fetchMonitoringConfig,
    staleTime: 60_000,
  });

  const metricsQuery = useQuery({
    queryKey: ["metrics-charts", range],
    queryFn: async () => {
      const to = new Date();
      const from = new Date(to.getTime() - RANGE_MINUTES[range] * 60_000);
      const fromIso = from.toISOString();
      const toIso = to.toISOString();

      const [
        reqProd,
        reqPay,
        errProd,
        errPay,
        latProd,
        latPay,
        dbQueryP95,
        dbProbeMs,
        dbErrRate,
      ] = await Promise.all([
        fetchMetricHistory({
          metric: "http_request_rate",
          service: "product-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "http_request_rate",
          service: "payment-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "http_error_rate",
          service: "product-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "http_error_rate",
          service: "payment-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "http_latency_p95_seconds",
          service: "product-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "http_latency_p95_seconds",
          service: "payment-api",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "db_query_latency_p95_seconds",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "db_health_latency_ms",
          from: fromIso,
          to: toIso,
        }),
        fetchMetricHistory({
          metric: "db_error_rate",
          from: fromIso,
          to: toIso,
        }),
      ]);

      return {
        reqProd,
        reqPay,
        errProd,
        errPay,
        latProd,
        latPay,
        dbQueryP95,
        dbProbeMs,
        dbErrRate,
      };
    },
    refetchInterval: refreshMs,
  });

  const requestRateData = useMemo(
    () =>
      mergeSeries(
        metricsQuery.data?.reqProd.points,
        metricsQuery.data?.reqPay.points,
      ),
    [metricsQuery.data],
  );
  const errorRateData = useMemo(
    () =>
      mergeSeries(
        metricsQuery.data?.errProd.points,
        metricsQuery.data?.errPay.points,
        (v) => Number((v * 100).toFixed(2)),
      ),
    [metricsQuery.data],
  );
  const latencyData = useMemo(
    () =>
      mergeSeries(
        metricsQuery.data?.latProd.points,
        metricsQuery.data?.latPay.points,
      ),
    [metricsQuery.data],
  );
  const dbQueryData = useMemo(
    () => mergeSeries(metricsQuery.data?.dbQueryP95.points, undefined),
    [metricsQuery.data],
  );
  const dbProbeData = useMemo(
    () => mergeSeries(metricsQuery.data?.dbProbeMs.points, undefined),
    [metricsQuery.data],
  );
  const dbErrorData = useMemo(
    () => mergeSeries(metricsQuery.data?.dbErrRate.points, undefined),
    [metricsQuery.data],
  );

  const hasData =
    requestRateData.length > 0 ||
    dbProbeData.length > 0 ||
    dbErrorData.length > 0;

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <h2 className="section-title">Metrics &amp; Time-Series</h2>
          <p className="page-subtitle">
            Derived sliding-window telemetry collected by Sentinel (gaps indicate null/unknown intervals).
          </p>
        </div>

        <div className="controls-bar" role="group" aria-label="Time Range Selector">
          {(["15m", "1h", "6h"] as TimeRangeKey[]).map((key) => (
            <button
              key={key}
              type="button"
              className={`secondary-button ${range === key ? "nav-link-active" : ""}`}
              onClick={() => setRange(key)}
            >
              {key}
            </button>
          ))}
        </div>
      </div>

      {metricsQuery.isLoading ? (
        <div className="empty-panel">Loading metric history...</div>
      ) : metricsQuery.isError ? (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Failed to Load Metrics</strong>
            <span>
              {metricsQuery.error instanceof Error
                ? metricsQuery.error.message
                : "Could not fetch metric history."}
            </span>
          </div>
        </div>
      ) : !hasData ? (
        <div className="empty-panel">
          No metric samples found for the selected {range} window.
        </div>
      ) : (
        <div className="charts-grid">
          <section className="chart-card">
            <h3 className="chart-title">HTTP Request Rate (req/s)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={requestRateData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit=" req/s" />
                  <Tooltip />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="product-api"
                    stroke="#3b82f6"
                    dot={false}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="secondary"
                    name="payment-api"
                    stroke="#34d399"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="chart-card">
            <h3 className="chart-title">HTTP Error Rate (%)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={errorRateData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit="%" />
                  <Tooltip />
                  <Legend />
                  {config && (
                    <ReferenceLine
                      y={config.error_rate_threshold * 100}
                      stroke="#f87171"
                      strokeDasharray="4 4"
                      label={`Threshold (${(config.error_rate_threshold * 100).toFixed(0)}%)`}
                    />
                  )}
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="product-api"
                    stroke="#60a5fa"
                    dot={false}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="secondary"
                    name="payment-api"
                    stroke="#fbbf24"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="chart-card">
            <h3 className="chart-title">HTTP Latency p95 (s)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={latencyData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit="s" />
                  <Tooltip />
                  <Legend />
                  {config && (
                    <ReferenceLine
                      y={config.latency_p95_threshold_seconds}
                      stroke="#f87171"
                      strokeDasharray="4 4"
                      label={`Threshold (${config.latency_p95_threshold_seconds}s)`}
                    />
                  )}
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="product-api"
                    stroke="#3b82f6"
                    dot={false}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="secondary"
                    name="payment-api"
                    stroke="#a78bfa"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="chart-card">
            <h3 className="chart-title">Database Query Latency p95 (s)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={dbQueryData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit="s" />
                  <Tooltip />
                  <Legend />
                  {config && (
                    <ReferenceLine
                      y={config.db_latency_threshold_seconds}
                      stroke="#f87171"
                      strokeDasharray="4 4"
                      label={`Threshold (${config.db_latency_threshold_seconds}s)`}
                    />
                  )}
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="db_query_p95 (s)"
                    stroke="#34d399"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="chart-card">
            <h3 className="chart-title">Database Health Probe Latency (ms)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={dbProbeData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit=" ms" />
                  <Tooltip />
                  <Legend />
                  {config && (
                    <ReferenceLine
                      y={config.db_latency_threshold_ms}
                      stroke="#f87171"
                      strokeDasharray="4 4"
                      label={`Threshold (${config.db_latency_threshold_ms} ms)`}
                    />
                  )}
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="db_health_probe (ms)"
                    stroke="#fbbf24"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="chart-card">
            <h3 className="chart-title">Database Errors (/s)</h3>
            <div className="chart-box">
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={dbErrorData}>
                  <CartesianGrid stroke="#1f2d45" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#9aa9c1" fontSize={11} />
                  <YAxis stroke="#9aa9c1" fontSize={11} unit="/s" />
                  <Tooltip />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="primary"
                    name="db_errors/s"
                    stroke="#f87171"
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
