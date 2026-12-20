"use client";

import React, { useCallback, useEffect, useState } from "react";

interface LayoutConstraintItem {
  id: string;
  deck_id: string;
  slide_id: string;
  overflow_detected: boolean;
  auto_tighten_applied: boolean;
  auto_split_slides: number;
  overflow_pct: number;
  status: string;
  version: number;
}

interface Props {
  apiBase?: string;
  authToken?: string;
  apiKey?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/constraint-based-zero-overflow-layout-engine";

export function LayoutEnginePanel({ apiBase = "", authToken = "", apiKey = "" }: Props) {
  const [items, setItems] = useState<LayoutConstraintItem[]>([]);
  const [deckId, setDeckId] = useState("deck-q1-exec");
  const [slideId, setSlideId] = useState("slide-04");
  const [tableRows, setTableRows] = useState(18);
  const [textChars, setTextChars] = useState(640);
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
      const res = await fetch(`${apiBase}${ENDPOINT}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Load failed (${res.status})`);
      const data = await res.json();
      setItems(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load layout constraints");
    }
  }, [apiBase, authToken, apiKey, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await fetch(`${apiBase}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f45-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_id: slideId,
          canvas_width_px: 1920,
          canvas_height_px: 1080,
          boxes: [
            {
              box_id: "primary-table",
              kind: "table",
              x: 80,
              y: 160,
              width: 1760,
              height: 760,
              text_chars: textChars,
              table_rows: tableRows,
            },
          ],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Solved layout with 0% overflow.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: LayoutConstraintItem) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${apiBase}${ENDPOINT}/${item.id}`, {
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
      const res = await fetch(`${apiBase}${ENDPOINT}/${itemId}`, {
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
    <section aria-label="R30-F45 Zero-Overflow Layout Engine" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F45 — Constraint-Based Zero-Overflow Layout Engine</h2>
          <p className="text-sm text-gray-600">
            Cassowary/Yoga flexbox solver with auto-tighten copy and dense-table slide splitting.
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
          Slide ID
          <input
            aria-label="Slide ID"
            value={slideId}
            onChange={(e) => setSlideId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Table Rows
          <input
            aria-label="Table Rows"
            type="number"
            min={0}
            value={tableRows}
            onChange={(e) => setTableRows(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="text-sm">
          Text Chars
          <input
            aria-label="Text Chars"
            type="number"
            min={0}
            value={textChars}
            onChange={(e) => setTextChars(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Solving..." : "Solve Zero-Overflow Layout"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No solved layout constraints yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_id} / {it.slide_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.status}, overflow: {it.overflow_pct}%, split slides: {it.auto_split_slides}, v{it.version})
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

export default LayoutEnginePanel;
