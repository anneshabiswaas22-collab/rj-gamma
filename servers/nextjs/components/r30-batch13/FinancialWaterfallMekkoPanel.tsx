"use client";

import React, { useCallback, useEffect, useState } from "react";

interface VarianceCalloutItem {
  id: string;
  label: string;
  delta_amount: number;
  delta_pct: number;
  direction: "favorable" | "unfavorable" | "neutral";
  callout_text: string;
}

interface FinancialChartItem {
  id: string;
  deck_id: string;
  slide_index: number;
  chart_type: "waterfall" | "marimekko" | "bridge_cagr";
  currency_code: string;
  computed_total_value: number;
  chart_xml_snippet: string;
  hmac_valid: boolean;
  status: string;
  version: number;
  variance_callouts?: VarianceCalloutItem[];
}

interface FinancialWaterfallMekkoPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/r30-f63/financial-chart-models";

export function FinancialWaterfallMekkoPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: FinancialWaterfallMekkoPanelProps) {
  const [items, setItems] = useState<FinancialChartItem[]>([]);
  const [selectedItem, setSelectedItem] = useState<FinancialChartItem | null>(null);
  const [deckId, setDeckId] = useState("deck-fin-q4");
  const [chartType, setChartType] = useState<"waterfall" | "marimekko" | "bridge_cagr">("waterfall");
  const [currencyCode, setCurrencyCode] = useState("USD");
  const [seriesInput, setSeriesInput] = useState(
    JSON.stringify(
      [
        { label: "Base Revenue", value: 1000 },
        { label: "Expansion", value: 250 },
        { label: "Churn", value: -50 },
      ],
      null,
      2
    )
  );
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const buildHeaders = useCallback(
    (extra: Record<string, string> = {}): HeadersInit => {
      const h: Record<string, string> = { "Content-Type": "application/json", ...extra };
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Load failed (${res.status})`);
      const data = await res.json();
      setItems(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load financial chart models");
    }
  }, [baseUrl, authToken, apiKey, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const parsedSeries = JSON.parse(seriesInput);
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f63-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_index: 1,
          chart_type: chartType,
          currency_code: currencyCode,
          series: parsedSeries,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      const created = (await res.json()) as FinancialChartItem;
      setSelectedItem(created);
      setStatusMsg(`Compiled ${created.chart_type} chart (${created.currency_code} ${created.computed_total_value}).`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleInspect(itemId: string) {
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Inspect failed (${res.status})`);
      const detail = (await res.json()) as FinancialChartItem;
      setSelectedItem(detail);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Inspect failed");
    }
  }

  async function handleDelete(itemId: string) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) throw new Error(`Delete failed (${res.status})`);
      if (selectedItem?.id === itemId) setSelectedItem(null);
      setStatusMsg(`Deleted ${itemId}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-label="R30-F63 Financial Waterfall, Mekko & Excel-to-Slide"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F63 — Financial Waterfall, Mekko &amp; Excel-to-Slide
          </h2>
          <p className="text-sm text-gray-600">
            Deterministic bridge and Marimekko calculator compiling native OpenXML chart snippets and variance callouts.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          className="rounded border px-3 py-1 text-sm"
        >
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <label className="text-sm">
          Deck ID
          <input
            aria-label="Deck ID"
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Chart Type
          <select
            aria-label="Chart Type"
            value={chartType}
            onChange={(e) =>
              setChartType(e.target.value as "waterfall" | "marimekko" | "bridge_cagr")
            }
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="waterfall">Waterfall</option>
            <option value="marimekko">Marimekko</option>
            <option value="bridge_cagr">Bridge CAGR</option>
          </select>
        </label>
        <label className="text-sm">
          Currency
          <input
            aria-label="Currency Code"
            value={currencyCode}
            onChange={(e) => setCurrencyCode(e.target.value.toUpperCase())}
            maxLength={8}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm md:col-span-3">
          Series JSON
          <textarea
            aria-label="Series JSON"
            value={seriesInput}
            onChange={(e) => setSeriesInput(e.target.value)}
            rows={4}
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
            required
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Compiling..." : "Compile Financial Chart"}
          </button>
        </div>
      </form>

      {statusMsg && (
        <p role="status" className="text-sm text-green-700">
          {statusMsg}
        </p>
      )}
      {errorMsg && (
        <p role="alert" className="text-sm text-red-700">
          {errorMsg}
        </p>
      )}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No financial chart models yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">{it.chart_type.toUpperCase()}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_id} slide {it.slide_index}, {it.currency_code} {it.computed_total_value},
                  HMAC={String(it.hmac_valid)}, {it.status}, v{it.version})
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleInspect(it.id)}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Inspect
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(it.id)}
                  className="rounded border border-red-300 px-2 py-1 text-xs text-red-700"
                >
                  Delete
                </button>
              </div>
            </li>
          ))
        )}
      </ul>

      {selectedItem && (
        <div aria-label="Selected Chart Model Details" className="rounded border p-3 space-y-2 text-sm">
          <h3 className="font-semibold">
            {selectedItem.id} — {selectedItem.chart_type} ({selectedItem.currency_code}{" "}
            {selectedItem.computed_total_value})
          </h3>
          {selectedItem.variance_callouts && selectedItem.variance_callouts.length > 0 && (
            <ul className="list-disc pl-5 text-xs space-y-1">
              {selectedItem.variance_callouts.map((c) => (
                <li key={c.id}>
                  <span className="font-medium">[{c.direction}]</span> {c.callout_text}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export default FinancialWaterfallMekkoPanel;
