"use client";

import React, { useCallback, useEffect, useState } from "react";

interface C2paVisualAssetItem {
  id: string;
  asset_format: string;
  c2pa_manifest_sha256: string;
  palette_compliance_score: number;
  preview_svg: string;
}

interface BrandVisualJobItem {
  id: string;
  deck_id: string;
  slide_index: number;
  brand_kit_id: string;
  palette_hex: string[];
  aspect_ratio: string;
  c2pa_manifest_sha256: string;
  hmac_valid: boolean;
  status: string;
  version: number;
  assets?: C2paVisualAssetItem[];
}

interface BrandAiVisualsBridgePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/r30-f64/brand-visual-jobs";

export function BrandAiVisualsBridgePanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: BrandAiVisualsBridgePanelProps) {
  const [items, setItems] = useState<BrandVisualJobItem[]>([]);
  const [selected, setSelected] = useState<BrandVisualJobItem | null>(null);
  const [deckId, setDeckId] = useState("deck-brand-r17");
  const [brandKitId, setBrandKitId] = useState("bk-atelier-primary");
  const [paletteInput, setPaletteInput] = useState("#112233,#445566,#FF8800");
  const [aspectRatio, setAspectRatio] = useState<"16:9" | "4:3" | "1:1" | "9:16">("16:9");
  const [prompt, setPrompt] = useState("Minimalist geometric keynote hero visual with warm accent");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load brand visual jobs");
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
      const paletteHex = paletteInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f64-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_index: 1,
          brand_kit_id: brandKitId,
          palette_hex: paletteHex,
          art_director_prompt: prompt,
          aspect_ratio: aspectRatio,
          asset_formats: ["svg", "png"],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      const created: BrandVisualJobItem = await res.json();
      setSelected(created);
      setStatusMsg(`Synthesized C2PA-signed visual job ${created.id}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleInspect(itemId: string) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Inspect failed (${res.status})`);
      const detail: BrandVisualJobItem = await res.json();
      setSelected(detail);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Inspect failed");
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
      if (selected?.id === itemId) setSelected(null);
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
      aria-label="R30-F64 Brand-Consistent AI Visuals Bridge R17"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F64 — Brand-Consistent AI Visuals Bridge R17
          </h2>
          <p className="text-sm text-gray-600">
            Synthesizes brand-palette-locked slide visuals with C2PA provenance manifests and HMAC verification.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-2">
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
          Brand Kit ID
          <input
            aria-label="Brand Kit ID"
            value={brandKitId}
            onChange={(e) => setBrandKitId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Palette Hex (comma-separated)
          <input
            aria-label="Palette Hex"
            value={paletteInput}
            onChange={(e) => setPaletteInput(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
            required
          />
        </label>
        <label className="text-sm">
          Aspect Ratio
          <select
            aria-label="Aspect Ratio"
            value={aspectRatio}
            onChange={(e) =>
              setAspectRatio(e.target.value as "16:9" | "4:3" | "1:1" | "9:16")
            }
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="16:9">16:9</option>
            <option value="4:3">4:3</option>
            <option value="1:1">1:1</option>
            <option value="9:16">9:16</option>
          </select>
        </label>
        <label className="text-sm md:col-span-2">
          Art Director Prompt
          <textarea
            aria-label="Art Director Prompt"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={2}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
            required
          />
        </label>
        <div className="md:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Synthesizing..." : "Generate Brand Visual"}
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

      <ul className="divide-y rounded border" aria-label="Brand visual jobs list">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No brand visual jobs yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">{it.brand_kit_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_id} slide {it.slide_index}, {it.aspect_ratio}, {it.status}, v{it.version}, HMAC={String(it.hmac_valid)})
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

      {selected && (
        <article
          aria-label="Selected brand visual job details"
          className="rounded border bg-gray-50 p-3 text-xs space-y-1"
        >
          <div className="font-semibold text-sm">Inspected: {selected.id}</div>
          <div>C2PA SHA-256: <span className="font-mono">{selected.c2pa_manifest_sha256}</span></div>
          <div>Palette: {selected.palette_hex.join(", ")}</div>
          <div>Assets: {selected.assets?.length ?? 0}</div>
        </article>
      )}
    </section>
  );
}

export default BrandAiVisualsBridgePanel;
