"use client";

import React, { useCallback, useEffect, useState } from "react";

interface VdrPublishJobItem {
  id: string;
  deck_id: string;
  vdr_room_name: string;
  recipient_email: string;
  nda_required: boolean;
  dynamic_watermark_enabled: boolean;
  r35_online: boolean;
  fallback_r01_pdf: boolean;
  publish_latency_ms: number;
  vdr_share_url: string;
  status: string;
  version: number;
}

interface VdrNdaPublishPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/r35-papermark-1-click-vdr-nda-publish";

export function VdrNdaPublishPanel({ authToken = "", apiKey = "", baseUrl = "" }: VdrNdaPublishPanelProps) {
  const [items, setItems] = useState<VdrPublishJobItem[]>([]);
  const [deckId, setDeckId] = useState("deck-series-b");
  const [vdrRoomName, setVdrRoomName] = useState("Series B Investor Room");
  const [recipientEmail, setRecipientEmail] = useState("partner@vc-example.com");
  const [ndaRequired, setNdaRequired] = useState(true);
  const [watermarkEnabled, setWatermarkEnabled] = useState(true);
  const [r35Online, setR35Online] = useState(true);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load VDR publish jobs");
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
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f51-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          vdr_room_name: vdrRoomName,
          recipient_email: recipientEmail,
          nda_required: ndaRequired,
          dynamic_watermark_enabled: watermarkEnabled,
          r35_online: r35Online,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(r35Online ? "Published deck to R35 Papermark VDR." : "R35 offline; generated R01 PDF fallback.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: VdrPublishJobItem) {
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
    <section aria-label="R30-F51 R35 Papermark 1-Click VDR & NDA Publish" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F51 — R35 Papermark 1-Click VDR &amp; NDA Publish</h2>
          <p className="text-sm text-gray-600">
            Publish decks to R35 Papermark VDR with dynamic email watermarking, NDA gating, and R01 PDF fallback.
          </p>
        </div>
        <button type="button" onClick={() => void loadItems()} className="rounded border px-3 py-1 text-sm">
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
          VDR Room Name
          <input
            aria-label="VDR Room Name"
            value={vdrRoomName}
            onChange={(e) => setVdrRoomName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Recipient Email
          <input
            aria-label="Recipient Email"
            type="email"
            value={recipientEmail}
            onChange={(e) => setRecipientEmail(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={ndaRequired}
            onChange={(e) => setNdaRequired(e.target.checked)}
          />
          NDA Required
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={watermarkEnabled}
            onChange={(e) => setWatermarkEnabled(e.target.checked)}
          />
          Dynamic Email Watermark
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={r35Online}
            onChange={(e) => setR35Online(e.target.checked)}
          />
          R35 Papermark Online
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Publishing..." : "Publish to VDR"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No VDR publish jobs yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.vdr_room_name}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_id}, {it.recipient_email}, {it.publish_latency_ms}ms, {it.status}, v{it.version})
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

export default VdrNdaPublishPanel;
