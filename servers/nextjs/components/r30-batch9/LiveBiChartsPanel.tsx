"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface LiveBiChartsPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ChartBindingItem {
  id: string;
  chart_title: string;
  sql_query: string;
  chart_engine: "echarts" | "ooxml";
  acl_policy_id: string;
  refresh_sla_ms: number;
  last_refresh_ms: number;
  cached_snapshot_tag: string | null;
  takeaway_callout: string;
  status: string;
  version: number;
}

export function LiveBiChartsPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: LiveBiChartsPanelProps) {
  const [items, setItems] = useState<ChartBindingItem[]>([]);
  const [chartTitle, setChartTitle] = useState("");
  const [sqlQuery, setSqlQuery] = useState("SELECT region, SUM(revenue) AS total FROM sales GROUP BY region");
  const [chartEngine, setChartEngine] = useState<"echarts" | "ooxml">("echarts");
  const [aclPolicyId, setAclPolicyId] = useState("r22:default-read");
  const [takeawayCallout, setTakeawayCallout] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editCallout, setEditCallout] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/live-r37-sql-bi-r07-auto-refresh-charts`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const h: Record<string, string> = {};
      if (includeJson) h["Content-Type"] = "application/json";
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: ChartBindingItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load live BI chart bindings");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chartTitle.trim()) {
      setError("Chart title is required.");
      return;
    }
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const idem = `r30-f42-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          chart_title: chartTitle.trim(),
          sql_query: sqlQuery.trim(),
          chart_engine: chartEngine,
          acl_policy_id: aclPolicyId.trim(),
          takeaway_callout: takeawayCallout.trim(),
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(body.message || `Create failed: HTTP ${res.status}`);
      }
      setChartTitle("");
      setTakeawayCallout("");
      setNotice("Live BI chart binding created.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const startEdit = (item: ChartBindingItem) => {
    setEditingId(item.id);
    setEditTitle(item.chart_title);
    setEditCallout(item.takeaway_callout);
    setError(null);
    setNotice(null);
  };

  const handleSaveEdit = async (item: ChartBindingItem) => {
    setError(null);
    setNotice(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({
        expected_version: item.version,
        chart_title: editTitle.trim(),
        takeaway_callout: editCallout.trim(),
      }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { message?: string };
      setError(body.message || `Update failed: HTTP ${res.status}`);
      return;
    }
    setEditingId(null);
    setNotice("Live BI chart binding updated.");
    await loadItems();
  };

  const handleDelete = async (id: string) => {
    setError(null);
    setNotice(null);
    const res = await fetch(`${endpoint}/${id}`, {
      method: "DELETE",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Delete failed: HTTP ${res.status}`);
      return;
    }
    setNotice("Live BI chart binding deleted.");
    await loadItems();
  };

  return (
    <section aria-label="R30-F42 Live SQL BI Charts" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F42 — Live R37 SQL BI &amp; R07 Auto-Refresh Charts
          </h2>
          <p className="text-xs text-slate-500">
            Read-only SQL guard, R22 query-level ACL checks, 20-chart refresh SLA (&lt;3000ms), and cached snapshot fallback.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          disabled={loading}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Chart Title
          <input
            type="text"
            value={chartTitle}
            onChange={(e) => setChartTitle(e.target.value)}
            placeholder="Regional Revenue Breakdown"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            required
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Chart Engine
          <select
            aria-label="Chart engine"
            value={chartEngine}
            onChange={(e) => setChartEngine(e.target.value as "echarts" | "ooxml")}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          >
            <option value="echarts">Apache ECharts</option>
            <option value="ooxml">OOXML Native Chart</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2">
          Read-Only SQL Query
          <textarea
            value={sqlQuery}
            onChange={(e) => setSqlQuery(e.target.value)}
            rows={2}
            className="rounded-md border border-slate-300 px-3 py-1.5 font-mono text-xs"
            required
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          R22 ACL Policy ID
          <input
            type="text"
            value={aclPolicyId}
            onChange={(e) => setAclPolicyId(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            required
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Takeaway Callout
          <input
            type="text"
            value={takeawayCallout}
            onChange={(e) => setTakeawayCallout(e.target.value)}
            placeholder="APAC grew 18% QoQ"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </label>
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Saving..." : "Create Live Chart Binding"}
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="mt-3 text-xs font-medium text-emerald-700">
          {notice}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200" aria-label="Live chart bindings">
        {items.map((item) => (
          <li key={item.id} className="flex flex-col gap-2 py-3 text-xs">
            {editingId === item.id ? (
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <input
                  type="text"
                  aria-label="Edit chart title"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-sm"
                />
                <input
                  type="text"
                  aria-label="Edit takeaway callout"
                  value={editCallout}
                  onChange={(e) => setEditCallout(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-sm"
                />
                <button
                  type="button"
                  onClick={() => void handleSaveEdit(item)}
                  className="rounded bg-indigo-600 px-2.5 py-1 text-white hover:bg-indigo-700"
                >
                  Save
                </button>
                <button
                  type="button"
                  onClick={() => setEditingId(null)}
                  className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-semibold text-slate-900">{item.chart_title}</span>{" "}
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                    {item.chart_engine} · {item.status} · v{item.version} · {item.last_refresh_ms}ms
                  </span>
                  {item.cached_snapshot_tag && (
                    <span className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
                      {item.cached_snapshot_tag}
                    </span>
                  )}
                  {item.takeaway_callout && <p className="mt-1 text-slate-600">{item.takeaway_callout}</p>}
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => startEdit(item)}
                    className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(item.id)}
                    className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
                  >
                    Delete
                  </button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
