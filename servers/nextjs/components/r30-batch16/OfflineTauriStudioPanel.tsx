"use client";

import React, { useCallback, useState } from "react";

export interface OfflineTauriStudioPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type SyncState = "offline_editing" | "synced" | "conflict_resolved";
type ConflictStrategy = "lww" | "manual_keep_local" | "manual_keep_remote";

interface OfflineCrdtMergeRecord {
  id: string;
  slide_index: number;
  conflict_strategy: ConflictStrategy;
  merged_hash_sha256: string;
}

interface OfflineStudioSessionRecord {
  id: string;
  deck_id: string;
  device_id: string;
  tauri_app_version: string;
  local_ollama_model: string | null;
  offline_pptx_sha256: string;
  sync_state: SyncState;
  signature_valid: boolean;
  version: number;
  crdt_merges?: OfflineCrdtMergeRecord[];
}

export function OfflineTauriStudioPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: OfflineTauriStudioPanelProps) {
  const [items, setItems] = useState<OfflineStudioSessionRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-offline-001");
  const [deviceId, setDeviceId] = useState("macbook-pro-tauri-01");
  const [tauriVersion, setTauriVersion] = useState("2.1.0");
  const [ollamaModel, setOllamaModel] = useState("llama3.1:8b");
  const [conflictStrategy, setConflictStrategy] = useState<ConflictStrategy>("lww");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f76/offline-tauri-studio`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} offline studio session(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f76-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          device_id: deviceId,
          tauri_app_version: tauriVersion,
          local_ollama_model: ollamaModel || null,
          conflict_strategy: conflictStrategy,
          crdt_vector_clock: { [deviceId]: 1 },
          sync_state: "offline_editing",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Created offline session ${created.id} for deck ${created.deck_id} (${created.sync_state}).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleMarkSynced = async (item: OfflineStudioSessionRecord) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          sync_state: "synced",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Marked session ${item.id} as synced.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Sync update failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted offline session ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f76-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f76-heading" className="text-lg font-semibold">
            R30-F76: Offline Tauri Desktop Slide Studio
          </h2>
          <p className="text-xs text-gray-600">
            Manage offline Tauri slide sessions, local Ollama models, SHA-256 PPTX snapshots, and CRDT merge strategies.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-5">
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
          Device ID
          <input
            value={deviceId}
            onChange={(e) => setDeviceId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Tauri Version
          <input
            value={tauriVersion}
            onChange={(e) => setTauriVersion(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Local Ollama Model
          <input
            value={ollamaModel}
            onChange={(e) => setOllamaModel(e.target.value)}
            placeholder="optional"
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Conflict Strategy
          <select
            value={conflictStrategy}
            onChange={(e) => setConflictStrategy(e.target.value as ConflictStrategy)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="lww">Last Write Wins (LWW)</option>
            <option value="manual_keep_local">Manual Keep Local</option>
            <option value="manual_keep_remote">Manual Keep Remote</option>
          </select>
        </label>
        <div className="md:col-span-5">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Start Offline Session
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
              <span className="font-semibold">{item.deck_id}</span> ({item.device_id}) — v
              {item.tauri_app_version}
              {item.local_ollama_model ? ` · ${item.local_ollama_model}` : ""} ·{" "}
              <span className="uppercase">{item.sync_state}</span> · rev {item.version} ·{" "}
              {item.signature_valid ? "HMAC OK" : "HMAC INVALID"}
            </div>
            <div className="flex gap-2">
              {item.sync_state !== "synced" && (
                <button
                  type="button"
                  onClick={() => handleMarkSynced(item)}
                  disabled={loading}
                  className="rounded border px-2 py-0.5 text-gray-800 hover:bg-gray-100"
                >
                  Mark Synced
                </button>
              )}
              <button
                type="button"
                onClick={() => handleDelete(item.id)}
                disabled={loading}
                className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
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
