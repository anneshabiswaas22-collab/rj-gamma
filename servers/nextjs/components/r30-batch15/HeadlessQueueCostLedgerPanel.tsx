"use client";

import React, { useCallback, useState } from "react";

export interface HeadlessQueueCostLedgerPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface HeadlessJobRecord {
  id: string;
  batch_name: string;
  deck_count: number;
  model_tier: string;
  tenant_budget_cap_usd: number;
  estimated_cost_usd: number;
  queue_name: string;
  status: string;
  version: number;
}

export function HeadlessQueueCostLedgerPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: HeadlessQueueCostLedgerPanelProps) {
  const [items, setItems] = useState<HeadlessJobRecord[]>([]);
  const [batchName, setBatchName] = useState("Q4 Enterprise ABM Run");
  const [deckCount, setDeckCount] = useState(50);
  const [modelTier, setModelTier] = useState<"economy" | "balanced" | "frontier">("balanced");
  const [budgetCap, setBudgetCap] = useState(25);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f75/headless-queue`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} queued batch job(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f75-ui-${Date.now()}` },
        body: JSON.stringify({
          batch_name: batchName,
          deck_count: Number(deckCount),
          model_tier: modelTier,
          tenant_budget_cap_usd: Number(budgetCap),
          queue_name: "decks-priority",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Queued ${created.batch_name} (${created.deck_count} decks, est. $${created.estimated_cost_usd}).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Enqueue failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted queue job ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f75-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f75-heading" className="text-lg font-semibold">
            R30-F75: Headless Generation Queue &amp; Cost Ledger
          </h2>
          <p className="text-xs text-gray-600">
            Enqueue high-throughput batch deck jobs with model-tier routing, tenant budget caps, and immutable cost ledgers.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="text-xs font-medium">
          Batch Name
          <input
            value={batchName}
            onChange={(e) => setBatchName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Deck Count
          <input
            type="number"
            min={1}
            max={5000}
            value={deckCount}
            onChange={(e) => setDeckCount(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Model Tier
          <select
            value={modelTier}
            onChange={(e) => setModelTier(e.target.value as "economy" | "balanced" | "frontier")}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="economy">Economy ($0.04/deck)</option>
            <option value="balanced">Balanced ($0.12/deck)</option>
            <option value="frontier">Frontier ($0.35/deck)</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Budget Cap (USD)
          <input
            type="number"
            min={1}
            step="0.5"
            value={budgetCap}
            onChange={(e) => setBudgetCap(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Enqueue Headless Batch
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
              <span className="font-semibold">{item.batch_name}</span> [{item.model_tier}] —{" "}
              {item.deck_count} decks, est. ${item.estimated_cost_usd} / cap ${item.tenant_budget_cap_usd} ({item.status})
            </div>
            <button
              type="button"
              onClick={() => handleDelete(item.id)}
              className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
