"use client";

import React, { useCallback, useEffect, useState } from "react";

interface PdfPrintJobItem {
  id: string;
  deck_id: string;
  slide_count: number;
  color_profile: string;
  pdf_standard: string;
  local_browser_fallback: boolean;
  render_latency_ms: number;
  status: string;
  version: number;
}

interface PdfPrintBridgePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/r01-gotenberg-pdf-ua2-cmyk-print-bridge";

export function PdfPrintBridgePanel({ authToken = "", apiKey = "", baseUrl = "" }: PdfPrintBridgePanelProps) {
  const [items, setItems] = useState<PdfPrintJobItem[]>([]);
  const [deckId, setDeckId] = useState("deck-board-print");
  const [slideCount, setSlideCount] = useState(20);
  const [colorProfile, setColorProfile] = useState("CMYK-FOGRA39");
  const [r01Online, setR01Online] = useState(true);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load print jobs");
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
        headers: buildHeaders({ "Idempotency-Key": `f50-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_count: slideCount,
          color_profile: colorProfile,
          pdf_standard: "PDF/UA-2",
          r01_online: r01Online,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Streamed pixel-exact PDF/UA-2 print job.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: PdfPrintJobItem) {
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
    <section aria-label="R30-F50 R01 Gotenberg PDF/UA-2 Print Bridge" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F50 — R01 Gotenberg PDF/UA-2 &amp; CMYK Print Bridge</h2>
          <p className="text-sm text-gray-600">
            Zero-disk streaming PDF/UA-2 &amp; CMYK export over R01 OWN-01 gRPC with browser print fallback.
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
          Slides
          <input
            aria-label="Slides"
            type="number"
            min={1}
            max={500}
            value={slideCount}
            onChange={(e) => setSlideCount(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="text-sm">
          Color Profile
          <select
            aria-label="Color Profile"
            value={colorProfile}
            onChange={(e) => setColorProfile(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="CMYK-FOGRA39">CMYK-FOGRA39</option>
            <option value="CMYK-SWOP">CMYK-SWOP</option>
            <option value="sRGB-PDFUA2">sRGB-PDFUA2</option>
          </select>
        </label>
        <label className="flex items-center gap-2 pt-5 text-sm">
          <input
            type="checkbox"
            checked={r01Online}
            onChange={(e) => setR01Online(e.target.checked)}
          />
          R01 gRPC Online
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Rendering..." : "Export PDF/UA-2"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No PDF/UA-2 print jobs yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.pdf_standard}, {it.color_profile}, {it.render_latency_ms}ms, {it.status}, v{it.version})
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

export default PdfPrintBridgePanel;
