"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface ExecDashboardsPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface ExecDashboardRenderPlan {
  algorithm: string;
  topological_order: string[];
  wave_count: number;
  dag_valid: boolean;
}

interface ExecDashboardKpiSummary {
  widget_count: number;
  total_metric_value: number;
  metric_type_counts: Record<string, number>;
}

interface ExecDashboardResult {
  dashboard_id: string;
  dashboard_name: string;
  status: string;
  version: number;
  has_embed_token: boolean;
  render_plan: ExecDashboardRenderPlan;
  kpi_aggregation: ExecDashboardKpiSummary;
  render_plan_ms: number;
  render_plan_sla_ok: boolean;
}

interface EmbedTokenResult {
  token_hmac: string;
  scopes: string[];
  expires_at: string;
  dashboard_version?: number;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/r37-embedded-analytics-executive-dashboards";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): ExecDashboardResult[] {
  if (Array.isArray(payload)) return payload as ExecDashboardResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as ExecDashboardResult[];
    if (Array.isArray(obj.data)) return obj.data as ExecDashboardResult[];
    if (Array.isArray(obj.results)) return obj.results as ExecDashboardResult[];
  }
  return [];
}

export function ExecDashboardsPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: ExecDashboardsPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [dashboardName, setDashboardName] = useState("Q4 Executive Overview");
  const [refreshSeconds, setRefreshSeconds] = useState("60");
  const [ttlSeconds, setTtlSeconds] = useState("900");
  const [dashboards, setDashboards] = useState<ExecDashboardResult[]>([]);
  const [dashboard, setDashboard] = useState<ExecDashboardResult | null>(null);
  const [embedToken, setEmbedToken] = useState<EmbedTokenResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f23-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadDashboards = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "GET",
        credentials: "include",
        headers: buildHeaders(false),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Load failed (${res.status})`));
        return;
      }
      const list = extractList(body);
      setDashboards(list);
      if (list.length > 0) {
        setDashboard((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadDashboards();
    }
  }, [authToken, apiKey, loadDashboards]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setEmbedToken(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          dashboard_name: dashboardName,
          refresh_interval_seconds: Number(refreshSeconds) || 60,
          widgets: [
            { widget_key: "mrr_base", metric_type: "revenue_mrr", depends_on: [], config: { value: 120000 } },
            { widget_key: "nrr_calc", metric_type: "retention_nrr", depends_on: ["mrr_base"], config: { value: 112 } },
          ],
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as ExecDashboardResult;
        setDashboard(created);
        setDashboards((prev) => [created, ...prev.filter((item) => item.dashboard_id !== created.dashboard_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleToggleStatus = async () => {
    if (!dashboard) return;
    setLoading(true);
    setError(null);
    const nextStatus = dashboard.status.toUpperCase() === "ACTIVE" ? "PAUSED" : "ACTIVE";
    try {
      const res = await fetch(`${resolvedBaseUrl}/${dashboard.dashboard_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: dashboard.version,
          status: nextStatus,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as ExecDashboardResult;
        setDashboard(updated);
        setDashboards((prev) => prev.map((item) => (item.dashboard_id === updated.dashboard_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Update failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleMintToken = async () => {
    if (!dashboard) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${dashboard.dashboard_id}/embed-token`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          scopes: ["dashboard:read", "kpi:read"],
          ttl_seconds: Number(ttlSeconds) || 900,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const minted = body as EmbedTokenResult;
        setEmbedToken(minted);
        const updated: ExecDashboardResult = {
          ...dashboard,
          version: minted.dashboard_version ?? dashboard.version + 1,
          has_embed_token: true,
        };
        setDashboard(updated);
        setDashboards((prev) => prev.map((item) => (item.dashboard_id === updated.dashboard_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Embed token mint failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleArchive = async () => {
    if (!dashboard) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${dashboard.dashboard_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = dashboard.dashboard_id;
        setDashboards((prev) => prev.filter((item) => item.dashboard_id !== deletedId));
        setDashboard(null);
        setEmbedToken(null);
        await loadDashboards();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f23-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f23-heading" className="text-lg font-semibold text-slate-900">
        R30-F23: R37 Embedded Analytics &amp; Executive Dashboards
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        DAG-validated widget pipelines via Kahn&apos;s topological sort, HMAC-SHA256 scoped embed tokens, tenant KPI aggregation, and &lt;80ms render-plan SLA.
      </p>
      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f23-dashboard-name" className="block text-xs font-medium text-slate-700">Dashboard Name</label>
            <input
              id="f23-dashboard-name"
              value={dashboardName}
              onChange={(e) => setDashboardName(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f23-refresh" className="block text-xs font-medium text-slate-700">Refresh Interval (s)</label>
            <input
              id="f23-refresh"
              type="number"
              min={5}
              value={refreshSeconds}
              onChange={(e) => setRefreshSeconds(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f23-ttl" className="block text-xs font-medium text-slate-700">Embed Token TTL (s)</label>
            <input
              id="f23-ttl"
              type="number"
              min={60}
              value={ttlSeconds}
              onChange={(e) => setTtlSeconds(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Working..." : "Create Dashboard"}
          </button>
          {(authToken || apiKey) && (
            <button
              type="button"
              onClick={() => void loadDashboards()}
              disabled={loading}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh ({dashboards.length})
            </button>
          )}
          {dashboard && (
            <>
              <button
                type="button"
                onClick={handleToggleStatus}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700"
              >
                {dashboard.status.toUpperCase() === "ACTIVE" ? "Pause Dashboard" : "Activate Dashboard"} (v{dashboard.version})
              </button>
              <button
                type="button"
                onClick={handleMintToken}
                disabled={loading}
                className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700"
              >
                Mint Embed Token
              </button>
              <button
                type="button"
                onClick={handleArchive}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700"
              >
                Delete Dashboard
              </button>
            </>
          )}
        </div>
      </form>
      {error && (
        <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
          {error}
        </div>
      )}
      {dashboards.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {dashboards.map((item) => (
            <button
              key={item.dashboard_id}
              type="button"
              onClick={() => {
                setDashboard(item);
                setEmbedToken(null);
              }}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                dashboard?.dashboard_id === item.dashboard_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.dashboard_name} ({item.status})
            </button>
          ))}
        </div>
      )}
      {dashboard && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {dashboard.dashboard_name} — <span className="font-mono">{dashboard.status}</span> (v{dashboard.version})
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Widgets: {dashboard.kpi_aggregation.widget_count} | DAG Order: {dashboard.render_plan.topological_order.join(" → ")} | Total KPI: {dashboard.kpi_aggregation.total_metric_value} | Plan: {dashboard.render_plan_ms}ms ({dashboard.render_plan_sla_ok ? "SLA OK" : "SLA BREACH"})
          </div>
          {embedToken && (
            <div className="mt-2 text-xs text-emerald-800">
              Token HMAC: <span className="font-mono">{embedToken.token_hmac.slice(0, 16)}...</span> | Scopes: {embedToken.scopes.join(", ")} | Expires: {embedToken.expires_at}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default ExecDashboardsPanel;
