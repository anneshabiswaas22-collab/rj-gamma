"use client";

import React, { useCallback, useState } from "react";

export interface BrandKitExtractorPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface BrandKitRecord {
  id: string;
  brand_name: string;
  source_kind: string;
  source_locator: string;
  primary_font_family: string;
  secondary_font_family: string;
  token_count: number;
  status: string;
  version: number;
}

export function BrandKitExtractorPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: BrandKitExtractorPanelProps) {
  const [items, setItems] = useState<BrandKitRecord[]>([]);
  const [brandName, setBrandName] = useState("Acme Cloud");
  const [sourceKind, setSourceKind] = useState<"url" | "pdf" | "figma">("url");
  const [sourceLocator, setSourceLocator] = useState("https://acme.example.com/brand");
  const [colorsCsv, setColorsCsv] = useState("#0F172A,#2563EB,#F59E0B");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f70/brand-kit-extractions`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} brand kit(s).`);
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
      const extracted_colors = colorsCsv
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean);
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { ...buildHeaders(), "Idempotency-Key": `f70-ui-${Date.now()}` },
        body: JSON.stringify({
          brand_name: brandName,
          source_kind: sourceKind,
          source_locator: sourceLocator,
          extracted_colors,
          primary_font_family: "Plus Jakarta Sans",
          secondary_font_family: "Inter",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(`Extracted ${created.token_count} DTCG tokens for ${created.brand_name}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Extract failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted brand kit ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f70-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f70-heading" className="text-lg font-semibold">
            R30-F70: Brand-Kit Auto-Extractor (URL / PDF / Figma)
          </h2>
          <p className="text-xs text-gray-600">
            Extract W3C DTCG color and typography tokens from public URLs, brand PDFs, or Figma files.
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
          Brand Name
          <input
            value={brandName}
            onChange={(e) => setBrandName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Source Type
          <select
            value={sourceKind}
            onChange={(e) => setSourceKind(e.target.value as "url" | "pdf" | "figma")}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="url">Public URL</option>
            <option value="pdf">Brand PDF</option>
            <option value="figma">Figma File</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Source Locator
          <input
            value={sourceLocator}
            onChange={(e) => setSourceLocator(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Hex Palette (CSV)
          <input
            value={colorsCsv}
            onChange={(e) => setColorsCsv(e.target.value)}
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
            Extract DTCG Brand Kit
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
              <span className="font-semibold">{item.brand_name}</span> [{item.source_kind}] —{" "}
              {item.token_count} DTCG tokens ({item.primary_font_family} / {item.secondary_font_family})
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
