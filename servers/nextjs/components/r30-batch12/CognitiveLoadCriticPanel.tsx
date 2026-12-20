"use client";

import React, { useCallback, useEffect, useState } from "react";

interface CognitiveLoadAuditItem {
  id: string;
  deck_id: string;
  slide_count: number;
  avg_word_count: number;
  cognitive_load_score: number;
  overloaded_slides_count: number;
  recommended_layout_remix: string;
  status: string;
  version: number;
}

interface CognitiveLoadCriticPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/ai-cognitive-load-visual-density-critic";

export function CognitiveLoadCriticPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: CognitiveLoadCriticPanelProps) {
  const [items, setItems] = useState<CognitiveLoadAuditItem[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-review");
  const [slideWordCount, setSlideWordCount] = useState("145");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load cognitive-load audits");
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
      const parsedCount = Math.max(0, Number.parseInt(slideWordCount, 10) || 0);
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f58-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slides: [
            { slide_index: 0, word_count: 45 },
            { slide_index: 1, word_count: parsedCount },
          ],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created cognitive-load & visual-density audit.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleMarkRemixed(item: CognitiveLoadAuditItem) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({ expected_version: item.version, status: "remixed" }),
      });
      if (!res.ok) throw new Error(`Update failed (${res.status})`);
      setStatusMsg(`Marked ${item.id} as remixed.`);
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
      aria-label="R30-F58 AI Cognitive-Load & Visual-Density Critic"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F58 — AI Cognitive-Load &amp; Visual-Density Critic
          </h2>
          <p className="text-sm text-gray-600">
            Detects dense and wall-of-text slides and recommends layout remixes.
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
          Sample Slide Word Count
          <input
            aria-label="Sample Slide Word Count"
            type="number"
            min={0}
            value={slideWordCount}
            onChange={(e) => setSlideWordCount(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Auditing..." : "Run Density Audit"}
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
          <li className="p-3 text-sm text-gray-500">No cognitive-load audits yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">{it.deck_id}</span>{" "}
                <span className="text-gray-600">
                  (score {it.cognitive_load_score}/100, {it.overloaded_slides_count}/
                  {it.slide_count} overloaded, remix: {it.recommended_layout_remix}, {it.status}, v
                  {it.version})
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleMarkRemixed(it)}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Mark Remixed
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

export default CognitiveLoadCriticPanel;
