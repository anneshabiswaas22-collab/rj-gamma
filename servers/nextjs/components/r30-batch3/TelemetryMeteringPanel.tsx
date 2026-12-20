"use client";

import React, { useCallback, useState } from "react";

export interface TelemetryMeteringPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface TelemetrySpanRecord {
  id: string;
  trace_id: string;
  service_name: string;
  latency_ms: number;
  status_code: number;
  cost_usd: number;
  sampled_reason: string;
}

interface TelemetryMetrics {
  total_spans: number;
  sampled_spans: number;
  dropped_spans: number;
  effective_sample_rate: number;
  error_traces_total: number;
  error_traces_retained_pct: number;
  high_latency_traces_total: number;
  high_latency_retained_pct: number;
  cost_anomaly_traces_total: number;
  cost_anomaly_retained_pct: number;
  total_cost_usd: number;
  p95_latency_ms: number;
  p99_latency_ms: number;
  instrumentation_overhead_ms: number;
  instrumentation_overhead_pct: number;
  overhead_within_sla: boolean;
  hash_algorithm: string;
  degraded_fallback: boolean;
}

interface TelemetryWindowResult {
  resource_id: string;
  window_label: string;
  status: string;
  version: number;
  audit_checksum: string;
  checksum_valid: boolean;
  metrics: TelemetryMetrics;
  spans?: TelemetrySpanRecord[];
}

export function TelemetryMeteringPanel({
  apiBaseUrl = "/api/v2/rj_gamma/r07-telemetry-error-usage-metering-hook",
  authToken,
  apiKey,
}: TelemetryMeteringPanelProps) {
  const [windowLabel, setWindowLabel] = useState("prod-deck-gen-5m-window");
  const [headSampleRate, setHeadSampleRate] = useState(0.1);
  const [latencySloMs, setLatencySloMs] = useState(500);
  const [costAnomalyUsd, setCostAnomalyUsd] = useState(0.05);
  const [activeWindow, setActiveWindow] = useState<TelemetryWindowResult | null>(null);
  const [windowsCount, setWindowsCount] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f11-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const refreshWindows = useCallback(async () => {
    const res = await fetch(apiBaseUrl, {
      method: "GET",
      credentials: "include",
      headers: buildHeaders(false),
    });
    if (res.ok) {
      const body = (await res.json()) as { count: number };
      setWindowsCount(body.count);
    }
  }, [apiBaseUrl, buildHeaders]);

  const handleIngestSample = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const payload = {
        window_label: windowLabel,
        head_sample_rate: headSampleRate,
        latency_slo_ms: latencySloMs,
        cost_anomaly_usd: costAnomalyUsd,
        spans: [
          {
            trace_id: "trace-ok-001",
            service_name: "slide-renderer",
            latency_ms: 120,
            status_code: 200,
            cost_usd: 0.002,
          },
          {
            trace_id: "trace-err-503",
            service_name: "llm-gateway",
            latency_ms: 210,
            status_code: 503,
            cost_usd: 0.004,
            error: true,
          },
          {
            trace_id: "trace-slow-001",
            service_name: "pptx-exporter",
            latency_ms: latencySloMs + 250,
            status_code: 200,
            cost_usd: 0.005,
          },
          {
            trace_id: "trace-cost-001",
            service_name: "video-synthesizer",
            latency_ms: 310,
            status_code: 200,
            cost_usd: costAnomalyUsd + 0.04,
          },
        ],
      };
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Telemetry ingest failed (${res.status})`);
      } else {
        setActiveWindow(body as TelemetryWindowResult);
        await refreshWindows();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleResolve = async () => {
    if (!activeWindow) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${activeWindow.resource_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: activeWindow.version, status: "RESOLVED" }),
      });
      const body = await res.json();
      if (res.ok) setActiveWindow(body as TelemetryWindowResult);
      else setError(body.message || `Update failed (${res.status})`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!activeWindow) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${activeWindow.resource_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setActiveWindow(null);
        await refreshWindows();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f11-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 id="r30-f11-heading" className="text-lg font-semibold text-slate-900">
            R30-F11: Telemetry, Error &amp; Usage Metering Hook
          </h2>
          <p className="text-sm text-slate-600">
            Head + tail adaptive sampling (SHA-256) preserving 100% of error, latency SLO, and cost anomaly traces.
          </p>
        </div>
        <button
          type="button"
          onClick={refreshWindows}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh Windows{windowsCount !== null ? ` (${windowsCount})` : ""}
        </button>
      </div>

      <form onSubmit={handleIngestSample} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="f11-label" className="block text-xs font-medium text-slate-700">
              Window Label
            </label>
            <input
              id="f11-label"
              type="text"
              value={windowLabel}
              onChange={(e) => setWindowLabel(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
              required
            />
          </div>
          <div>
            <label htmlFor="f11-head-rate" className="block text-xs font-medium text-slate-700">
              Head Sample Rate (0-1)
            </label>
            <input
              id="f11-head-rate"
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={headSampleRate}
              onChange={(e) => setHeadSampleRate(Number(e.target.value))}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
            />
          </div>
          <div>
            <label htmlFor="f11-latency-slo" className="block text-xs font-medium text-slate-700">
              Latency SLO (ms)
            </label>
            <input
              id="f11-latency-slo"
              type="number"
              min={1}
              step={50}
              value={latencySloMs}
              onChange={(e) => setLatencySloMs(Number(e.target.value))}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
            />
          </div>
          <div>
            <label htmlFor="f11-cost-anomaly" className="block text-xs font-medium text-slate-700">
              Cost Anomaly (USD)
            </label>
            <input
              id="f11-cost-anomaly"
              type="number"
              min={0.001}
              step={0.01}
              value={costAnomalyUsd}
              onChange={(e) => setCostAnomalyUsd(Number(e.target.value))}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Sampling..." : "Ingest Telemetry Window"}
          </button>
          {activeWindow && (
            <>
              <button
                type="button"
                onClick={handleResolve}
                disabled={loading}
                className="rounded-md border border-emerald-500 px-3 py-2 text-sm font-medium text-emerald-700 hover:bg-emerald-50"
              >
                Mark Resolved (v{activeWindow.version})
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50"
              >
                Delete Window (Cascade Spans)
              </button>
            </>
          )}
        </div>
      </form>

      {error && (
        <div role="alert" className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
          {error}
        </div>
      )}

      {activeWindow && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            Window: <span className="font-mono">{activeWindow.resource_id}</span> ({activeWindow.status})
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Sampled {activeWindow.metrics.sampled_spans}/{activeWindow.metrics.total_spans} spans |{" "}
            Overhead: {activeWindow.metrics.instrumentation_overhead_ms}ms ({activeWindow.metrics.instrumentation_overhead_pct}%) |{" "}
            p95: {activeWindow.metrics.p95_latency_ms}ms | Cost: ${activeWindow.metrics.total_cost_usd.toFixed(4)}
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Retention — Errors: {activeWindow.metrics.error_traces_retained_pct}% ({activeWindow.metrics.error_traces_total}) |{" "}
            High Latency: {activeWindow.metrics.high_latency_retained_pct}% ({activeWindow.metrics.high_latency_traces_total}) |{" "}
            Cost Anomaly: {activeWindow.metrics.cost_anomaly_retained_pct}% ({activeWindow.metrics.cost_anomaly_traces_total})
          </div>
        </div>
      )}
    </section>
  );
}

export default TelemetryMeteringPanel;
