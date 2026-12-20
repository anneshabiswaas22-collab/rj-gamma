"use client";

import React, { useCallback, useEffect, useState } from "react";

type ChartType = "bar" | "line" | "pie" | "scatter" | "radar" | "mekko";

interface ChartCompileItem {
  id: string;
  deck_id: string;
  slide_id: string;
  chart_type: ChartType;
  native_ooxml_editable: boolean;
  svg_fallback_used: boolean;
  chart_xml_sha256: string;
  embedded_xlsx_sha256: string;
  status: string;
  version: number;
}

interface Props {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/native-editable-pptx-chart-xml-compiler";

export function PptxChartCompilerPanel({ authToken = "", apiKey = "", baseUrl = "" }: Props) {
  const [items, setItems] = useState<ChartCompileItem[]>([]);
  const [deckId, setDeckId] = useState("deck-q1-exec");
  const [slideId, setSlideId] = useState("slide-05");
  const [chartType, setChartType] = useState<ChartType>("bar");
  const [seriesName, setSeriesName] = useState("Revenue");
  const [categoriesCsv, setCategoriesCsv] = useState("Q1,Q2,Q3,Q4");
  const [valuesCsv, setValuesCsv] = useState("120,145,160,190");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load chart compilations");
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
      const categories = categoriesCsv
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean);
      const values = valuesCsv
        .split(",")
        .map((v) => Number(v.trim()))
        .filter((n) => Number.isFinite(n));
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f48-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_id: slideId,
          chart_type: chartType,
          series: [{ series_name: seriesName, categories, values }],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(`Compiled ${chartType} chart artifact.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: ChartCompileItem) {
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
      aria-label="R30-F48 Native Editable PPTX Chart XML Compiler"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F48 — Native Editable PPTX &lt;c:chart&gt; XML Compiler
          </h2>
          <p className="text-sm text-gray-600">
            Compiles native OOXML chartSpace XML for bar, line, pie, and scatter charts with SVG
            fallback for radar and mekko.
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
          Chart Type
          <select
            aria-label="Chart Type"
            value={chartType}
            onChange={(e) => setChartType(e.target.value as ChartType)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="bar">Bar (OOXML)</option>
            <option value="line">Line (OOXML)</option>
            <option value="pie">Pie (OOXML)</option>
            <option value="scatter">Scatter (OOXML)</option>
            <option value="radar">Radar (SVG Fallback)</option>
            <option value="mekko">Mekko (SVG Fallback)</option>
          </select>
        </label>
        <label className="text-sm">
          Series Name
          <input
            aria-label="Series Name"
            value={seriesName}
            onChange={(e) => setSeriesName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Categories (comma-separated)
          <input
            aria-label="Categories"
            value={categoriesCsv}
            onChange={(e) => setCategoriesCsv(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="text-sm">
          Values (comma-separated)
          <input
            aria-label="Values"
            value={valuesCsv}
            onChange={(e) => setValuesCsv(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Compiling..." : "Compile PPTX Chart"}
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
          <li className="p-3 text-sm text-gray-500">No compiled PPTX charts yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">
                  {it.deck_id} / {it.slide_id} ({it.chart_type})
                </span>{" "}
                <span className="text-gray-600">
                  [{it.native_ooxml_editable ? "OOXML editable" : "SVG fallback"} · {it.status} · v
                  {it.version}]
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

export default PptxChartCompilerPanel;
