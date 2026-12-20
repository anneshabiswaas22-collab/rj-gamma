"use client";

import React, { useCallback, useEffect, useState } from "react";

interface TranslationJobItem {
  id: string;
  deck_id: string;
  source_lang: string;
  target_lang: string;
  slide_count: number;
  rtl_mirrored: boolean;
  f45_reflow_applied: boolean;
  glossary_terms_locked: number;
  text_expansion_pct: number;
  translation_latency_sec: number;
  status: string;
  version: number;
}

interface TranslationRtlPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/multilingual-slide-translation-rtl-mirror";

export function TranslationRtlPanel({ authToken = "", apiKey = "", baseUrl = "" }: TranslationRtlPanelProps) {
  const [items, setItems] = useState<TranslationJobItem[]>([]);
  const [deckId, setDeckId] = useState("deck-global-q4");
  const [sourceLang, setSourceLang] = useState("en");
  const [targetLang, setTargetLang] = useState("ar");
  const [slideCount, setSlideCount] = useState(30);
  const [expansionPct, setExpansionPct] = useState(18.5);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load translation jobs");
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
        headers: buildHeaders({ "Idempotency-Key": `f54-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          source_lang: sourceLang,
          target_lang: targetLang,
          slide_count: slideCount,
          text_expansion_pct: expansionPct,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(`Created ${targetLang.toUpperCase()} translation job for ${deckId}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: TranslationJobItem) {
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
    <section
      aria-label="R30-F54 Multilingual Slide Translation & RTL Mirror"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F54 — Multilingual Slide Translation &amp; RTL Mirror</h2>
          <p className="text-sm text-gray-600">
            AST text-swap translation with automatic RTL mirroring, F45 auto-fit reflow, and tenant glossary locks.
          </p>
        </div>
        <button type="button" onClick={() => void loadItems()} className="rounded border px-3 py-1 text-sm">
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-5">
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
          Source Lang
          <input
            aria-label="Source Language"
            value={sourceLang}
            onChange={(e) => setSourceLang(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Target Lang
          <select
            aria-label="Target Language"
            value={targetLang}
            onChange={(e) => setTargetLang(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="ar">ar (Arabic RTL)</option>
            <option value="he">he (Hebrew RTL)</option>
            <option value="fa">fa (Persian RTL)</option>
            <option value="ur">ur (Urdu RTL)</option>
            <option value="fr">fr (French)</option>
            <option value="de">de (German)</option>
            <option value="es">es (Spanish)</option>
          </select>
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
          Expansion %
          <input
            aria-label="Text Expansion Percent"
            type="number"
            min={0}
            max={200}
            step={0.5}
            value={expansionPct}
            onChange={(e) => setExpansionPct(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <div className="md:col-span-5">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Translating..." : "Translate & Mirror"}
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
          <li className="p-3 text-sm text-gray-500">No translation jobs yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.source_lang}→{it.target_lang}, {it.rtl_mirrored ? "RTL" : "LTR"},
                  {it.f45_reflow_applied ? " F45-reflow," : ""} {it.translation_latency_sec}s, {it.status}, v
                  {it.version})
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

export default TranslationRtlPanel;
