"use client";

import React, { useCallback, useState } from "react";

export interface AutonomousQbrRefresherPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface QbrAnomalyFlag {
  id: string;
  metric_name: string;
  variance_pct: number;
  severity: "high" | "medium";
  cfo_highlighted: boolean;
}

interface QbrRefreshRunRecord {
  id: string;
  deck_id: string;
  fiscal_quarter: string;
  cron_schedule: string;
  hitl_draft_only: boolean;
  anomaly_threshold_pct: number;
  anomaly_count: number;
  status: "draft_ready" | "cfo_review" | "approved";
  version: number;
  anomalies?: QbrAnomalyFlag[];
}

export function AutonomousQbrRefresherPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: AutonomousQbrRefresherPanelProps) {
  const [items, setItems] = useState<QbrRefreshRunRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-board-q4-2026");
  const [fiscalQuarter, setFiscalQuarter] = useState("FY26-Q4");
  const [cronSchedule, setCronSchedule] = useState("0 6 1 */3 *");
  const [thresholdPct, setThresholdPct] = useState(15);
  const [revenueVariance, setRevenueVariance] = useState(18.5);
  const [marginVariance, setMarginVariance] = useState(-4.2);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f78/autonomous-qbr-refresher`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} QBR refresh run(s).`);
    } catch (err) {
      setStatusMsg(`Load failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [endpoint, buildHeaders]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { ...buildHeaders(), "Idempotency-Key": `f78-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          fiscal_quarter: fiscalQuarter,
          cron_schedule: cronSchedule,
          hitl_draft_only: true,
          anomaly_threshold_pct: Number(thresholdPct),
          metric_variances: {
            revenue_growth_pct: Number(revenueVariance),
            gross_margin_pct: Number(marginVariance),
          },
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created: QbrRefreshRunRecord = await res.json();
      setStatusMsg(
        `Created QBR refresh ${created.deck_id} (${created.fiscal_quarter}) — status: ${created.status}, anomalies: ${created.anomaly_count}.`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Refresh failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleApprove = async (item: QbrRefreshRunRecord) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({ expected_version: item.version, status: "approved" }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Approved QBR refresh run ${item.id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Approve failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted QBR refresh run ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f78-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f78-heading" className="text-lg font-semibold">
            R30-F78: Autonomous QBR &amp; Board-Deck Refresher
          </h2>
          <p className="text-xs text-gray-600">
            Schedule HITL draft-only quarterly board-deck refreshes with anomaly threshold detection and CFO review highlights.
          </p>
        </div>
        <button
          type="button"
          onClick={loadItems}
          disabled={loading}
          className="rounded border px-3 py-1 text-xs font-medium hover:bg-gray-100"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <label className="text-xs font-medium">
          Deck ID
          <input
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Fiscal Quarter
          <input
            value={fiscalQuarter}
            onChange={(e) => setFiscalQuarter(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Cron Schedule
          <input
            value={cronSchedule}
            onChange={(e) => setCronSchedule(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Anomaly Threshold (%)
          <input
            type="number"
            min={0.1}
            step="0.5"
            value={thresholdPct}
            onChange={(e) => setThresholdPct(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Revenue Variance (%)
          <input
            type="number"
            step="0.1"
            value={revenueVariance}
            onChange={(e) => setRevenueVariance(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Gross Margin Variance (%)
          <input
            type="number"
            step="0.1"
            value={marginVariance}
            onChange={(e) => setMarginVariance(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Run QBR Draft Refresh
          </button>
        </div>
      </form>

      {statusMsg && (
        <p role="status" className="mt-2 text-xs text-gray-700">
          {statusMsg}
        </p>
      )}

      <ul className="mt-3 space-y-2">
        {items.map((item) => (
          <li key={item.id} className="flex items-center justify-between rounded border p-2 text-xs">
            <div>
              <span className="font-semibold">{item.deck_id}</span> ({item.fiscal_quarter}) —{" "}
              cron: <code>{item.cron_schedule}</code>, anomalies: {item.anomaly_count} (threshold{" "}
              {item.anomaly_threshold_pct}%), status: <strong>{item.status}</strong>, v{item.version}
              {item.status === "cfo_review" && (
                <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
                  CFO Highlight
                </span>
              )}
            </div>
            <div className="flex gap-2">
              {item.status !== "approved" && (
                <button
                  type="button"
                  onClick={() => handleApprove(item)}
                  className="rounded border border-green-300 px-2 py-0.5 text-green-700 hover:bg-green-50"
                >
                  Approve
                </button>
              )}
              <button
                type="button"
                onClick={() => handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
