"use client";

import React, { useCallback, useState } from "react";

export interface MultiFormatReflowPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ReflowRecord {
  id: string;
  deck_id: string;
  title: string;
  source_format: string;
  target_formats: string[];
  block_count: number;
  reading_time_sec: number;
  status: string;
  version: number;
}

export function MultiFormatReflowPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: MultiFormatReflowPanelProps) {
  const [items, setItems] = useState<ReflowRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-board");
  const [title, setTitle] = useState("Q4 Strategy Reflow");
  const [sourceFormat, setSourceFormat] = useState<"16:9_deck" | "a4_memo" | "mobile_vertical_9_16">("16:9_deck");
  const [summaryText, setSummaryText] = useState("ARR grew 42% YoY with 124% enterprise NRR.");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f65/reflow-documents`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} reflow document(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f65-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          title,
          source_format: sourceFormat,
          target_formats: ["16:9_deck", "a4_memo", "mobile_vertical_9_16"],
          semantic_ast: [
            { block_id: "b1", kind: "heading", text: title, priority: 1 },
            { block_id: "b2", kind: "metric", text: summaryText, priority: 2 },
          ],
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(`Compiled reflow ${created.id} across ${created.target_formats.length} formats.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted reflow ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f65-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f65-heading" className="text-lg font-semibold">
            R30-F65: Multi-Format Reflow (16:9 &lt;-&gt; Memo &lt;-&gt; Mobile)
          </h2>
          <p className="text-xs text-gray-600">
            Compile a single semantic AST into synchronized 16:9 slides, A4 memos, and 9:16 mobile stories.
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
          Deck ID
          <input
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Document Title
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Source Format
          <select
            value={sourceFormat}
            onChange={(e) =>
              setSourceFormat(e.target.value as "16:9_deck" | "a4_memo" | "mobile_vertical_9_16")
            }
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="16:9_deck">16:9 Deck</option>
            <option value="a4_memo">A4 Memo</option>
            <option value="mobile_vertical_9_16">Mobile 9:16</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Key Narrative Block
          <input
            value={summaryText}
            onChange={(e) => setSummaryText(e.target.value)}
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
            Compile Multi-Format Reflow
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
              <span className="font-semibold">{item.title}</span> ({item.source_format} -&gt;{" "}
              {item.target_formats.join(", ")}) — {item.block_count} blocks, ~{item.reading_time_sec}s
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
