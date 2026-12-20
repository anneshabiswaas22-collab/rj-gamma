"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface OfflinePwaSyncPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface MobileMutationRecord {
  id: string;
  cursor_id: string;
  client_seq: number;
  entity_ref: string;
  op_type: "UPSERT" | "DELETE" | "PATCH" | "ACK";
  replayed: boolean;
  created_at: string;
}

interface SyncCursorItem {
  id: string;
  cursor_id: string;
  tenant_id: string;
  status: string;
  version: number;
  device_id: string;
  cursor_seq: number;
  push_endpoint_hash: string;
  pwa_score: number;
  degraded_fallback_used: boolean;
  mutations: MobileMutationRecord[];
  created_at: string;
  updated_at: string;
}

interface CursorListResponse {
  items?: SyncCursorItem[];
  total?: number;
}

export function OfflinePwaSyncPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: OfflinePwaSyncPanelProps) {
  const [deviceId, setDeviceId] = useState("ios-pwa-001");
  const [pushEndpoint, setPushEndpoint] = useState(
    "https://fcm.googleapis.com/fcm/send/example-subscription-token"
  );
  const [pwaScore, setPwaScore] = useState(98);
  const [items, setItems] = useState<SyncCursorItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/offline-first-responsive-pwa-push-alerts`;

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

  const loadCursors = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as CursorListResponse;
      setItems(data.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sync cursors");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadCursors();
  }, [loadCursors]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const idem = `r30-f34-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          device_id: deviceId,
          push_endpoint: pushEndpoint,
          pwa_score: pwaScore,
          initial_cursor_seq: 0,
          pending_mutations: [],
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setNotice("Offline PWA sync cursor registered (push endpoint SHA-256 hashed).");
      await loadCursors();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleReplayQueue = async (item: SyncCursorItem) => {
    setError(null);
    setNotice(null);
    const nextSeq = item.cursor_seq + 1;
    const res = await fetch(`${endpoint}/${item.id}/replay-queue`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({
        mutations: [
          {
            client_seq: nextSeq,
            entity_ref: `slide-deck:${item.device_id}`,
            op_type: "UPSERT",
          },
          {
            client_seq: nextSeq + 1,
            entity_ref: `push-alert:${item.device_id}`,
            op_type: "ACK",
          },
        ],
      }),
    });
    if (!res.ok) {
      setError(`Replay failed: HTTP ${res.status}`);
      return;
    }
    setNotice(`Replayed offline queue for ${item.device_id}; cursor advanced.`);
    await loadCursors();
  };

  const handlePauseOrArchive = async (
    item: SyncCursorItem,
    nextStatus: "PAUSED" | "ARCHIVED"
  ) => {
    setError(null);
    setNotice(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({
        expected_version: item.version,
        status: nextStatus,
      }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    setNotice(`Cursor ${item.device_id} updated to ${nextStatus}.`);
    await loadCursors();
  };

  const handleDelete = async (cursorId: string) => {
    setError(null);
    setNotice(null);
    const res = await fetch(`${endpoint}/${cursorId}`, {
      method: "DELETE",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Delete failed: HTTP ${res.status}`);
      return;
    }
    setNotice("Sync cursor and associated mutations deleted.");
    await loadCursors();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F34 — Offline-First Responsive PWA &amp; Push Alerts
          </h2>
          <p className="text-xs text-slate-500">
            Monotonic cursor sync, offline mutation queue replay, SHA-256 hashed push endpoints, and Lighthouse PWA &ge; 95 gate.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadCursors()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid gap-3 sm:grid-cols-3">
          <input
            aria-label="Device ID"
            value={deviceId}
            onChange={(e) => setDeviceId(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="Device ID"
            required
          />
          <input
            aria-label="Push subscription HTTPS endpoint"
            type="url"
            value={pushEndpoint}
            onChange={(e) => setPushEndpoint(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm sm:col-span-1"
            placeholder="https://..."
            required
          />
          <input
            aria-label="Lighthouse PWA score"
            type="number"
            min={0}
            max={100}
            value={pwaScore}
            onChange={(e) => setPwaScore(Number(e.target.value))}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            required
          />
        </div>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Syncing..." : "Register Device Cursor"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}
      {notice && (
        <p className="mt-3 text-xs font-medium text-emerald-700">{notice}</p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li
            key={item.id}
            className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
          >
            <div>
              <span className="font-semibold text-slate-900">{item.device_id}</span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.status} · v{item.version} · seq {item.cursor_seq} · PWA {item.pwa_score}
              </span>
              <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                hash: {item.push_endpoint_hash.slice(0, 16)}…
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void handleReplayQueue(item)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Replay Offline Queue
              </button>
              <button
                type="button"
                onClick={() => void handlePauseOrArchive(item, "PAUSED")}
                className="rounded border border-amber-300 px-2 py-1 text-amber-800 hover:bg-amber-50"
              >
                Pause
              </button>
              <button
                type="button"
                onClick={() => void handlePauseOrArchive(item, "ARCHIVED")}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Archive
              </button>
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
    </div>
  );
}
