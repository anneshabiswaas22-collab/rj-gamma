"use client";

import React, { useCallback, useEffect, useState } from "react";

interface RemotionVideoJobItem {
  id: string;
  deck_id: string;
  slide_count: number;
  voice_id: string;
  voice_consent_verified: boolean;
  pacing_pass_enabled: boolean;
  word_timestamp_sync: boolean;
  render_duration_sec: number;
  status: string;
  version: number;
}

interface RemotionVoiceoverPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/r09-remotion-video-r02-voiceover-bridge";

export function RemotionVoiceoverPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: RemotionVoiceoverPanelProps) {
  const [items, setItems] = useState<RemotionVideoJobItem[]>([]);
  const [deckId, setDeckId] = useState("deck-launch-video");
  const [slideCount, setSlideCount] = useState(10);
  const [voiceId, setVoiceId] = useState("r02-narrator-en-v1");
  const [voiceConsentVerified, setVoiceConsentVerified] = useState(true);
  const [pacingPassEnabled, setPacingPassEnabled] = useState(true);
  const [wordTimestampSync, setWordTimestampSync] = useState(true);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load Remotion video jobs");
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
        headers: buildHeaders({ "Idempotency-Key": `f52-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_count: slideCount,
          voice_id: voiceId,
          voice_consent_verified: voiceConsentVerified,
          pacing_pass_enabled: pacingPassEnabled,
          word_timestamp_sync: wordTimestampSync,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created R09 Remotion video & R02 voiceover bridge job.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: RemotionVideoJobItem) {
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
      aria-label="R30-F52 R09 Remotion Video & R02 Voiceover Bridge"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F52 — R09 Remotion Video &amp; R02 Voiceover Bridge</h2>
          <p className="text-sm text-gray-600">
            Export Slide-AST &amp; speaker notes into R09 Remotion scene tracks with R02 word-timestamp sync.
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
          Slides
          <input
            aria-label="Slides"
            type="number"
            min={1}
            max={200}
            value={slideCount}
            onChange={(e) => setSlideCount(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="text-sm">
          R02 Voice ID
          <input
            aria-label="R02 Voice ID"
            value={voiceId}
            onChange={(e) => setVoiceId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={voiceConsentVerified}
            onChange={(e) => setVoiceConsentVerified(e.target.checked)}
          />
          Voice Consent Verified
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={pacingPassEnabled}
            onChange={(e) => setPacingPassEnabled(e.target.checked)}
          />
          Pacing Pass Enabled
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={wordTimestampSync}
            onChange={(e) => setWordTimestampSync(e.target.checked)}
          />
          Word Timestamp Sync
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Rendering..." : "Render Video & Voiceover"}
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
          <li className="p-3 text-sm text-gray-500">No Remotion video jobs yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.voice_id}, {it.slide_count} slides, {it.render_duration_sec}s, {it.status}, v{it.version})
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

export default RemotionVoiceoverPanel;
