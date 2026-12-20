"use client";

import React, { useCallback, useEffect, useState } from "react";

interface SyncRevisionItem {
  id: string;
  direction: string;
  slides_changed_count: number;
  payload_sha256: string;
  synced_at: string;
}

interface ExternalSyncLinkItem {
  id: string;
  deck_id: string;
  provider: string;
  external_file_id: string;
  sync_direction: string;
  oauth_scopes: string[];
  conflict_strategy: string;
  signature_valid: boolean;
  status: string;
  version: number;
  revisions?: SyncRevisionItem[];
}

interface GslidesSharepointSyncPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/r30-f62/external-sync-links";

export function GslidesSharepointSyncPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: GslidesSharepointSyncPanelProps) {
  const [items, setItems] = useState<ExternalSyncLinkItem[]>([]);
  const [selected, setSelected] = useState<ExternalSyncLinkItem | null>(null);
  const [deckId, setDeckId] = useState("deck-exec-q4");
  const [provider, setProvider] = useState("google_slides");
  const [externalFileId, setExternalFileId] = useState("1AbCdEfGhIjKlMnOpQrStUv");
  const [syncDirection, setSyncDirection] = useState("bidirectional");
  const [conflictStrategy, setConflictStrategy] = useState("last_write_wins");
  const [oauthScopes, setOauthScopes] = useState(
    "https://www.googleapis.com/auth/presentations,https://www.googleapis.com/auth/drive.file"
  );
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load sync links");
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
      const scopes = oauthScopes
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f62-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          provider,
          external_file_id: externalFileId,
          sync_direction: syncDirection,
          conflict_strategy: conflictStrategy,
          oauth_scopes: scopes,
          changed_slide_ids: ["slide-1"],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created live sync link.");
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
      const data = await res.json();
      setSelected(data);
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
      aria-label="R30-F62 Google Slides & M365 SharePoint Live Sync"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F62 — Google Slides &amp; M365 SharePoint Live Sync
          </h2>
          <p className="text-sm text-gray-600">
            Manage scoped OAuth live-sync links, conflict strategies, and revision checksums.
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
          Provider
          <select
            aria-label="Provider"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="google_slides">Google Slides</option>
            <option value="m365_sharepoint">M365 SharePoint</option>
          </select>
        </label>
        <label className="text-sm">
          External File ID
          <input
            aria-label="External File ID"
            value={externalFileId}
            onChange={(e) => setExternalFileId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Sync Direction
          <select
            aria-label="Sync Direction"
            value={syncDirection}
            onChange={(e) => setSyncDirection(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="push">Push</option>
            <option value="pull">Pull</option>
            <option value="bidirectional">Bidirectional</option>
          </select>
        </label>
        <label className="text-sm">
          Conflict Strategy
          <select
            aria-label="Conflict Strategy"
            value={conflictStrategy}
            onChange={(e) => setConflictStrategy(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="last_write_wins">Last Write Wins</option>
            <option value="manual_merge">Manual Merge</option>
            <option value="source_wins">Source Wins</option>
          </select>
        </label>
        <label className="text-sm md:col-span-3">
          OAuth Scopes (comma-separated, no wildcards)
          <input
            aria-label="OAuth Scopes"
            value={oauthScopes}
            onChange={(e) => setOauthScopes(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
            required
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Creating..." : "Create Sync Link"}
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

      <ul className="divide-y rounded border" aria-label="External sync links">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No external sync links yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">{it.provider}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_id} → {it.external_file_id}, {it.sync_direction},{" "}
                  {it.conflict_strategy}, {it.status}, v{it.version})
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
        <div aria-label="Sync link details" className="rounded border bg-gray-50 p-3 text-sm space-y-1">
          <div className="font-medium">Inspecting {selected.id}</div>
          <div>
            HMAC Verified: {String(selected.signature_valid)} | Scopes:{" "}
            {selected.oauth_scopes.join(", ")}
          </div>
          <div>Revisions: {selected.revisions?.length ?? 0}</div>
        </div>
      )}
    </section>
  );
}

export default GslidesSharepointSyncPanel;
