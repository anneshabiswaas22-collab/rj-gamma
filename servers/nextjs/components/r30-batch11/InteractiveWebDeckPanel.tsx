"use client";

import React, { useCallback, useEffect, useState } from "react";

interface WebDeckItem {
  id: string;
  deck_id: string;
  title: string;
  widget_count: number;
  lcp_ms: number;
  lcp_under_1200ms: boolean;
  static_png_fallback_ready: boolean;
  status: string;
  version: number;
}

interface InteractiveWebDeckPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/interactive-web-deck-runtime-live-widgets";

export function InteractiveWebDeckPanel({ authToken = "", apiKey = "", baseUrl = "" }: InteractiveWebDeckPanelProps) {
  const [items, setItems] = useState<WebDeckItem[]>([]);
  const [deckId, setDeckId] = useState("deck-roi-showcase");
  const [title, setTitle] = useState("Enterprise ROI Live Web Deck");
  const [widgetType, setWidgetType] = useState("roi_calc");
  const [widgetLabel, setWidgetLabel] = useState("3-Year ROI Calculator");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load web decks");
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
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f55-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          title,
          widgets: [{ widget_type: widgetType, label: widgetLabel, config: { sandboxed: true } }],
          pptx_export_capture_png: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Published interactive web deck with sandboxed widget.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: WebDeckItem) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({ expected_version: item.version, status: "archived" }),
      });
      if (!res.ok) throw new Error(`Update failed (${res.status})`);
      setStatusMsg(`Archived ${item.id}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setBusy(false);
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
      setStatusMsg(`Deleted ${itemId}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="R30-F55 Interactive Web-Deck Runtime" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F55 — Interactive Web-Deck Runtime &amp; Live Widgets</h2>
          <p className="text-sm text-gray-600">
            Sandboxed iframe ROI calculators &amp; live forms with &lt;1.2s LCP and PPTX static PNG fallback.
          </p>
        </div>
        <button type="button" onClick={() => void loadItems()} className="rounded border px-3 py-1 text-sm">
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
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
          Title
          <input
            aria-label="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Widget Type
          <select
            aria-label="Widget Type"
            value={widgetType}
            onChange={(e) => setWidgetType(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="roi_calc">ROI Calculator</option>
            <option value="lead_form">Lead Form</option>
            <option value="live_poll">Live Poll</option>
            <option value="r07_chart">R07 Live Chart</option>
          </select>
        </label>
        <label className="text-sm">
          Widget Label
          <input
            aria-label="Widget Label"
            value={widgetLabel}
            onChange={(e) => setWidgetLabel(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Publishing..." : "Publish Web Deck"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No interactive web decks yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.title}</span>{" "}
                <span className="text-gray-600">
                  ({it.widget_count} widgets, LCP {it.lcp_ms}ms, {it.status}, v{it.version})
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleArchive(it)}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Archive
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
    </section>
  );
}

export default InteractiveWebDeckPanel;
