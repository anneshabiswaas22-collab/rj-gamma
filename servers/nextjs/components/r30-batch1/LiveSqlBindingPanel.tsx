"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";

export type LiveBindingStatus = "loading" | "empty" | "error" | "active" | "degraded";

export interface LiveSqlBindingSpecView {
  query_name: string;
  sql: string;
  chart_type: string;
  kpi_metric?: string | null;
  refresh_interval_seconds: number;
  parameters?: Record<string, unknown>;
}

export interface LiveSqlBindingItem {
  id: string;
  tenant_id: string;
  status: string;
  version: number;
  lamport_clock: number;
  spec: LiveSqlBindingSpecView;
  state: Record<string, unknown>;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  latency_ms: number;
  updated_at: string;
}

export interface LiveSqlBindingPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

interface ListBindingsResponse {
  items?: LiveSqlBindingItem[];
  count?: number;
  degraded_fallback_used?: boolean;
}

const ENDPOINT_SLUG = "/api/v2/rj_gamma/live-r37-sql-chart-kpi-data-binding";

function buildHeaders(
  authToken?: string,
  apiKey?: string,
  includeIdempotency?: boolean,
): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  if (apiKey) {
    headers["X-API-Key"] = apiKey;
  }
  if (includeIdempotency) {
    headers["Idempotency-Key"] = `r30-f03-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  }
  return headers;
}

export function LiveSqlBindingPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: LiveSqlBindingPanelProps): React.ReactElement {
  const [bindings, setBindings] = useState<LiveSqlBindingItem[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [degradedFallbackUsed, setDegradedFallbackUsed] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create form state matching LiveBindingCreateRequest
  const [queryName, setQueryName] = useState<string>("");
  const [sql, setSql] = useState<string>("SELECT region, SUM(revenue) AS total FROM sales GROUP BY region");
  const [chartType, setChartType] = useState<string>("bar");
  const [kpiMetric, setKpiMetric] = useState<string>("total_revenue");
  const [refreshInterval, setRefreshInterval] = useState<number>(60);

  const loadBindings = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to load SQL bindings (HTTP ${res.status})`);
      }
      const data = (await res.json()) as ListBindingsResponse;
      setBindings(Array.isArray(data.items) ? data.items : []);
      setDegradedFallbackUsed(Boolean(data.degraded_fallback_used));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load SQL bindings");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, baseUrl]);

  useEffect(() => {
    void loadBindings();
  }, [loadBindings]);

  const panelState: LiveBindingStatus = useMemo(() => {
    if (loading && bindings.length === 0) {
      return "loading";
    }
    if (error && bindings.length === 0) {
      return "error";
    }
    if (bindings.length === 0) {
      return "empty";
    }
    const anyDegraded =
      degradedFallbackUsed || bindings.some((item) => item.degraded_fallback_used);
    return anyDegraded ? "degraded" : "active";
  }, [bindings, degradedFallbackUsed, error, loading]);

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = queryName.trim();
    const trimmedSql = sql.trim();
    if (!trimmedName || !trimmedSql) {
      setError("Query name and read-only SELECT SQL are required.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        spec: {
          query_name: trimmedName,
          sql: trimmedSql,
          chart_type: chartType.trim() || "kpi",
          kpi_metric: kpiMetric.trim() || null,
          refresh_interval_seconds: refreshInterval,
          parameters: {},
        },
      };

      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "POST",
        headers: buildHeaders(authToken, apiKey, true),
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to create SQL binding (HTTP ${res.status})`);
      }
      const created = (await res.json()) as LiveSqlBindingItem;
      setQueryName("");
      setNotice(`Created binding "${created.spec.query_name}" (v${created.version}, L${created.lamport_clock}).`);
      await loadBindings();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create SQL binding");
    } finally {
      setSubmitting(false);
    }
  };

  const handleApplyDelta = async (item: LiveSqlBindingItem) => {
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const nextLamport = item.lamport_clock + 1;
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${item.id}/delta`, {
        method: "PATCH",
        headers: buildHeaders(authToken, apiKey),
        body: JSON.stringify({
          expected_version: item.version,
          lamport_clock: nextLamport,
          delta: {
            last_synced_at: new Date().toISOString(),
            sync_seq: nextLamport,
          },
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Delta patch failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as LiveSqlBindingItem;
      setNotice(`Applied Lamport delta to "${updated.spec.query_name}" (v${updated.version}, L${updated.lamport_clock}).`);
      await loadBindings();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply delta patch");
    } finally {
      setBusyId(null);
    }
  };

  const handleCompact = async (item: LiveSqlBindingItem) => {
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${item.id}/compact`, {
        method: "POST",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Compaction failed (HTTP ${res.status})`);
      }
      const compacted = (await res.json()) as LiveSqlBindingItem & { compacted_deltas?: number };
      setNotice(
        `Compacted "${compacted.spec.query_name}" (${compacted.compacted_deltas ?? 0} deltas compacted, v${compacted.version}).`,
      );
      await loadBindings();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to compact binding snapshots");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (item: LiveSqlBindingItem) => {
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${item.id}`, {
        method: "DELETE",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Delete failed (HTTP ${res.status})`);
      }
      setNotice(`Deleted binding ${item.id}.`);
      await loadBindings();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete SQL binding");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      role="region"
      aria-label="Live SQL Chart and KPI Data Bindings"
      aria-busy={loading || submitting}
      data-panel-state={panelState}
      className="rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-sm"
    >
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            Live R37 SQL Chart &amp; KPI Data Bindings (R30-F03)
          </h2>
          <p className="text-xs text-slate-500">
            Read-only SELECT bindings synchronized with Lamport clocks and HMAC audit chains.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span
            role="status"
            aria-live="polite"
            data-status-badge={panelState}
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold uppercase ${
              panelState === "error"
                ? "bg-red-100 text-red-800"
                : panelState === "degraded"
                  ? "bg-amber-100 text-amber-900"
                  : panelState === "active"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-slate-100 text-slate-700"
            }`}
          >
            {panelState}
          </span>
          <button
            type="button"
            onClick={() => void loadBindings()}
            disabled={loading}
            aria-label="Refresh live SQL bindings"
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </header>

      <form
        onSubmit={(e) => void handleCreate(e)}
        aria-label="Create live SQL binding"
        className="mb-5 grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Query Name
          <input
            type="text"
            required
            maxLength={128}
            value={queryName}
            onChange={(e) => setQueryName(e.target.value)}
            placeholder="quarterly_revenue"
            aria-label="Query name"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Chart Type
          <select
            value={chartType}
            onChange={(e) => setChartType(e.target.value)}
            aria-label="Chart type"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          >
            <option value="kpi">kpi</option>
            <option value="bar">bar</option>
            <option value="line">line</option>
            <option value="area">area</option>
            <option value="pie">pie</option>
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          KPI Metric (optional)
          <input
            type="text"
            maxLength={128}
            value={kpiMetric}
            onChange={(e) => setKpiMetric(e.target.value)}
            placeholder="total_revenue"
            aria-label="KPI metric"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Refresh Interval (s)
          <input
            type="number"
            min={5}
            max={86400}
            value={refreshInterval}
            onChange={(e) => setRefreshInterval(Math.max(5, Math.min(86400, Number(e.target.value) || 60)))}
            aria-label="Refresh interval seconds"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2 lg:col-span-4">
          Read-Only SQL (SELECT only)
          <textarea
            required
            rows={2}
            value={sql}
            onChange={(e) => setSql(e.target.value)}
            aria-label="Read-only SQL query"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
          />
        </label>

        <div className="sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            disabled={submitting}
            aria-label="Create live SQL binding"
            className="rounded-md bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {submitting ? "Creating..." : "Create SQL Binding"}
          </button>
        </div>
      </form>

      {error && (
        <div
          role="alert"
          className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-800"
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800"
        >
          {notice}
        </div>
      )}

      {panelState === "loading" && (
        <p role="status" aria-live="polite" className="text-sm text-slate-600">
          Loading live SQL chart and KPI bindings...
        </p>
      )}

      {panelState === "empty" && (
        <div
          role="status"
          className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-600"
        >
          No live SQL chart or KPI bindings configured for this tenant yet.
        </div>
      )}

      {bindings.length > 0 && (
        <ul className="space-y-3" aria-label="Configured live SQL bindings">
          {bindings.map((item) => {
            const isBusy = busyId === item.id;
            return (
              <li
                key={item.id}
                className={`rounded-lg border p-3.5 ${
                  item.degraded_fallback_used
                    ? "border-amber-200 bg-amber-50"
                    : "border-slate-200 bg-white"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-slate-900">
                        {item.spec.query_name}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                        v{item.version}
                      </span>
                      <span className="rounded bg-blue-50 px-1.5 py-0.5 font-mono text-[11px] text-blue-800">
                        L{item.lamport_clock}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">
                      {item.id} · Chart: {item.spec.chart_type}
                      {item.spec.kpi_metric ? ` · KPI: ${item.spec.kpi_metric}` : ""} · Refresh:{" "}
                      {item.spec.refresh_interval_seconds}s · {item.latency_ms.toFixed(1)}ms
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handleApplyDelta(item)}
                      aria-label={`Apply delta to ${item.spec.query_name}`}
                      className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                    >
                      Apply Delta
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handleCompact(item)}
                      aria-label={`Compact deltas for ${item.spec.query_name}`}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      Compact
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handleDelete(item)}
                      aria-label={`Delete ${item.spec.query_name}`}
                      className="rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                    >
                      Delete
                    </button>
                  </div>
                </div>

                <pre
                  aria-label={`Read-only SQL query for ${item.spec.query_name}`}
                  className="mt-2 overflow-x-auto rounded-md bg-slate-100 p-2 font-mono text-[11px] text-slate-800"
                >
                  {item.spec.sql}
                </pre>

                <p className="mt-2 font-mono text-[11px] text-slate-500">
                  HMAC: {item.audit_checksum.slice(0, 16)}...
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export default LiveSqlBindingPanel;
