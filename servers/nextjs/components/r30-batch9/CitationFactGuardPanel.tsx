"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface CitationFactGuardPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface CitationItem {
  id: string;
  deck_id: string;
  slide_index: number;
  claim_text: string;
  source_chunk_id: string | null;
  footnote_label: string;
  verify_badge_required: boolean;
  badge: string;
  ungrounded_ratio: number;
  threshold_passed: boolean;
  status: string;
  version: number;
}

export function CitationFactGuardPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: CitationFactGuardPanelProps) {
  const [items, setItems] = useState<CitationItem[]>([]);
  const [deckId, setDeckId] = useState("deck-default");
  const [slideIndex, setSlideIndex] = useState(0);
  const [claimText, setClaimText] = useState("");
  const [sourceChunkId, setSourceChunkId] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editClaimText, setEditClaimText] = useState("");
  const [editSourceChunkId, setEditSourceChunkId] = useState("");
  const [loading, setLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/evidence-anchored-citation-fact-guard`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const headers: Record<string, string> = {};
      if (includeJson) headers["Content-Type"] = "application/json";
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
      return headers;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`Load failed: HTTP ${res.status}`);
      const data = (await res.json()) as { items?: CitationItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load citations");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!claimText.trim()) {
      setError("Claim text is required.");
      return;
    }
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const idem = `r30-f43-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          deck_id: deckId.trim() || "deck-default",
          slide_index: Number(slideIndex) || 0,
          claim_text: claimText.trim(),
          source_chunk_id: sourceChunkId.trim() || null,
          zero_external_leaks: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setClaimText("");
      setSourceChunkId("");
      setStatusMessage("Citation saved and checked by Fact-Guard.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const startEdit = (item: CitationItem) => {
    setEditingId(item.id);
    setEditClaimText(item.claim_text);
    setEditSourceChunkId(item.source_chunk_id ?? "");
    setError(null);
    setStatusMessage(null);
  };

  const handleUpdate = async (item: CitationItem) => {
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(true),
        body: JSON.stringify({
          expected_version: item.version,
          claim_text: editClaimText.trim(),
          source_chunk_id: editSourceChunkId.trim() || null,
          zero_external_leaks: true,
        }),
      });
      if (!res.ok) throw new Error(`Update failed: HTTP ${res.status}`);
      setEditingId(null);
      setStatusMessage("Citation updated.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${endpoint}/${id}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (!res.ok) throw new Error(`Delete failed: HTTP ${res.status}`);
      setStatusMessage("Citation deleted.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  };

  return (
    <section
      aria-label="R30-F43 Evidence-Anchored Citation and Fact-Guard Panel"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F43 — Evidence-Anchored Citation &amp; Fact-Guard
          </h2>
          <p className="text-xs text-slate-500">
            Links source chunks to slide footnotes, attaches [Verify] badges when ungrounded, and blocks external leaks.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          disabled={loading}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Deck ID
          <input
            type="text"
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            required
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Slide Index
          <input
            type="number"
            min={0}
            value={slideIndex}
            onChange={(e) => setSlideIndex(Number(e.target.value))}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2">
          Claim Text
          <input
            type="text"
            value={claimText}
            onChange={(e) => setClaimText(e.target.value)}
            placeholder="Enter slide claim text..."
            required
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2">
          Source Chunk ID (leave blank to trigger [Verify] badge)
          <input
            type="text"
            value={sourceChunkId}
            onChange={(e) => setSourceChunkId(e.target.value)}
            placeholder="e.g. chunk-001"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </label>
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Saving..." : "Add Citation"}
          </button>
        </div>
      </form>

      {statusMessage && (
        <p role="status" className="mt-3 text-xs font-medium text-emerald-700">
          {statusMessage}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200" aria-label="Citation list">
        {items.map((item) => (
          <li key={item.id} className="flex flex-col gap-2 py-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="font-semibold text-slate-900">{item.footnote_label}</span>{" "}
                <span
                  className={
                    item.verify_badge_required
                      ? "rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-800"
                      : "rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800"
                  }
                >
                  {item.badge}
                </span>{" "}
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                  {item.status} · v{item.version} · ratio {(item.ungrounded_ratio * 100).toFixed(2)}%
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => startEdit(item)}
                  className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                >
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(item.id)}
                  className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
                >
                  Delete
                </button>
              </div>
            </div>

            {editingId === item.id ? (
              <div className="flex flex-col gap-2 rounded bg-slate-50 p-2">
                <input
                  type="text"
                  aria-label="Edit claim text"
                  value={editClaimText}
                  onChange={(e) => setEditClaimText(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-xs"
                />
                <input
                  type="text"
                  aria-label="Edit source chunk ID"
                  value={editSourceChunkId}
                  onChange={(e) => setEditSourceChunkId(e.target.value)}
                  placeholder="Source chunk ID"
                  className="rounded border border-slate-300 px-2 py-1 text-xs"
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleUpdate(item)}
                    className="rounded bg-indigo-600 px-2 py-1 text-white hover:bg-indigo-700"
                  >
                    Save
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingId(null)}
                    className="rounded border border-slate-300 px-2 py-1 text-slate-700"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : (
              <p className="text-slate-700">{item.claim_text}</p>
            )}
          </li>
        ))}
        {!loading && items.length === 0 && (
          <li className="py-3 text-xs text-slate-500">No citations recorded yet.</li>
        )}
      </ul>
    </section>
  );
}
