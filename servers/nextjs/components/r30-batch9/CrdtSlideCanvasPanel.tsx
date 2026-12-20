"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface CrdtSlideCanvasPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface CanvasPin {
  id: string;
  x_pos: number;
  y_pos: number;
  comment_text: string;
  resolved: boolean;
  author_id: string;
}

interface CrdtSlideDocItem {
  id: string;
  deck_id: string;
  slide_id: string;
  vector_clock: Record<string, number>;
  sync_p95_ms: number;
  sync_sla_met: boolean;
  slide_acl_scope: string;
  per_slide_split: boolean;
  status: string;
  version: number;
  pins: CanvasPin[];
}

export function CrdtSlideCanvasPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: CrdtSlideCanvasPanelProps) {
  const [deckId, setDeckId] = useState("deck-alpha");
  const [slideId, setSlideId] = useState("slide-1");
  const [aclScope, setAclScope] = useState("tenant:editor");
  const [pinText, setPinText] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editStatus, setEditStatus] = useState<"ACTIVE" | "LOCKED" | "DEGRADED" | "ARCHIVED">("ACTIVE");
  const [editAcl, setEditAcl] = useState("tenant:editor");
  const [items, setItems] = useState<CrdtSlideDocItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/multi-player-crdt-slide-canvas-pins`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const h: Record<string, string> = {};
      if (includeJson) h["Content-Type"] = "application/json";
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: CrdtSlideDocItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load CRDT slide docs");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const idem = `r30-f44-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const pins = pinText.trim()
        ? [{ x_pos: 50, y_pos: 50, comment_text: pinText.trim(), resolved: false }]
        : [];
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          deck_id: deckId.trim(),
          slide_id: slideId.trim(),
          vector_clock: { local: 1 },
          remote_vector_clock: { peer: 1 },
          crdt_state: { layers: ["bg", "content"] },
          sync_p95_ms: 14.5,
          slide_acl_scope: aclScope.trim() || "tenant:editor",
          deck_slide_count: 10,
          pins,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setPinText("");
      setNotice("Created CRDT slide canvas document.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const startEdit = (item: CrdtSlideDocItem) => {
    setEditingId(item.id);
    setEditStatus(item.status as "ACTIVE" | "LOCKED" | "DEGRADED" | "ARCHIVED");
    setEditAcl(item.slide_acl_scope);
    setError(null);
    setNotice(null);
  };

  const handleUpdate = async (item: CrdtSlideDocItem) => {
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(true),
        body: JSON.stringify({
          expected_version: item.version,
          status: editStatus,
          slide_acl_scope: editAcl.trim() || item.slide_acl_scope,
        }),
      });
      if (!res.ok) throw new Error(`Update failed: HTTP ${res.status}`);
      setEditingId(null);
      setNotice(`Updated ${item.slide_id}.`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    }
  };

  const handleDelete = async (id: string) => {
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${endpoint}/${id}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (!res.ok) throw new Error(`Delete failed: HTTP ${res.status}`);
      setNotice("Deleted CRDT slide canvas document.");
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  };

  return (
    <section
      aria-label="R30-F44 Multi-Player CRDT Slide Canvas and Pins"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F44 — Multi-Player CRDT Slide Canvas &amp; Pins
          </h2>
          <p className="text-xs text-slate-500">
            Vector-clock merged slide docs, &lt;40ms sync SLA tracking, per-slide split, and spatial pin annotations.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap gap-3">
        <label className="sr-only" htmlFor="f44-deck-id">
          Deck ID
        </label>
        <input
          id="f44-deck-id"
          type="text"
          value={deckId}
          onChange={(e) => setDeckId(e.target.value)}
          placeholder="Deck ID"
          required
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <label className="sr-only" htmlFor="f44-slide-id">
          Slide ID
        </label>
        <input
          id="f44-slide-id"
          type="text"
          value={slideId}
          onChange={(e) => setSlideId(e.target.value)}
          placeholder="Slide ID"
          required
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <label className="sr-only" htmlFor="f44-acl-scope">
          Slide ACL scope
        </label>
        <input
          id="f44-acl-scope"
          type="text"
          value={aclScope}
          onChange={(e) => setAclScope(e.target.value)}
          placeholder="ACL scope"
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <label className="sr-only" htmlFor="f44-pin-text">
          Initial pin comment
        </label>
        <input
          id="f44-pin-text"
          type="text"
          value={pinText}
          onChange={(e) => setPinText(e.target.value)}
          placeholder="Optional pin comment"
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Saving..." : "Create Slide Doc"}
        </button>
      </form>

      {notice && (
        <p role="status" aria-live="polite" className="mt-3 text-xs font-medium text-emerald-700">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
            <div className="space-y-0.5">
              <div>
                <span className="font-semibold text-slate-900">
                  {item.deck_id} / {item.slide_id}
                </span>{" "}
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                  {item.status} · v{item.version} · {item.sync_p95_ms}ms{" "}
                  {item.sync_sla_met ? "SLA OK" : "SLA BREACH"} · pins {item.pins.length}
                </span>
              </div>
              {editingId === item.id && (
                <div className="mt-1 flex flex-wrap items-center gap-2">
                  <select
                    aria-label={`Status for ${item.slide_id}`}
                    value={editStatus}
                    onChange={(e) =>
                      setEditStatus(e.target.value as "ACTIVE" | "LOCKED" | "DEGRADED" | "ARCHIVED")
                    }
                    className="rounded border border-slate-300 px-2 py-1 text-xs"
                  >
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="LOCKED">LOCKED</option>
                    <option value="DEGRADED">DEGRADED</option>
                    <option value="ARCHIVED">ARCHIVED</option>
                  </select>
                  <input
                    aria-label={`ACL scope for ${item.slide_id}`}
                    type="text"
                    value={editAcl}
                    onChange={(e) => setEditAcl(e.target.value)}
                    className="rounded border border-slate-300 px-2 py-1 text-xs"
                  />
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
                    className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
            <div className="flex gap-2">
              {editingId !== item.id && (
                <button
                  type="button"
                  onClick={() => startEdit(item)}
                  className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                >
                  Edit
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
