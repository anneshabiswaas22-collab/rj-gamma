"use client";

import React, { useCallback, useState } from "react";

export interface LivePresenterPollsPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface PresenterSessionRecord {
  id: string;
  deck_id: string;
  current_slide_index: number;
  total_slides: number;
  qr_join_code: string;
  anon_voting_enabled: boolean;
  status: string;
  version: number;
}

export function LivePresenterPollsPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: LivePresenterPollsPanelProps) {
  const [items, setItems] = useState<PresenterSessionRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-keynote-2026");
  const [currentSlideIndex, setCurrentSlideIndex] = useState(1);
  const [totalSlides, setTotalSlides] = useState(12);
  const [anonVotingEnabled, setAnonVotingEnabled] = useState(true);
  const [pollQuestion, setPollQuestion] = useState("Which feature should launch first?");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f67/presenter-sessions`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} presenter session(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f67-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          current_slide_index: currentSlideIndex,
          total_slides: totalSlides,
          anon_voting_enabled: anonVotingEnabled,
          polls: pollQuestion.trim()
            ? [
                {
                  question: pollQuestion.trim(),
                  options: ["Option A", "Option B", "Option C"],
                  is_open: true,
                },
              ]
            : [],
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Started session ${created.id} (QR join code: ${created.qr_join_code}).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleAdvanceSlide = async (item: PresenterSessionRecord) => {
    if (item.current_slide_index >= item.total_slides) return;
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          current_slide_index: item.current_slide_index + 1,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(
        `Advanced ${item.id} to slide ${item.current_slide_index + 1}/${item.total_slides}.`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Update failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted presenter session ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f67-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f67-heading" className="text-lg font-semibold">
            R30-F67: Live Presenter Mode, Polls &amp; Phone Remote
          </h2>
          <p className="text-xs text-gray-600">
            Launch live presentation sessions with QR phone remote pairing and anonymous audience polls.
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
          Starting Slide
          <input
            type="number"
            min={1}
            max={totalSlides}
            value={currentSlideIndex}
            onChange={(e) => setCurrentSlideIndex(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Total Slides
          <input
            type="number"
            min={1}
            value={totalSlides}
            onChange={(e) => setTotalSlides(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Initial Poll Question
          <input
            value={pollQuestion}
            onChange={(e) => setPollQuestion(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="flex items-center gap-4 md:col-span-4">
          <label className="flex items-center gap-2 text-xs font-medium">
            <input
              type="checkbox"
              checked={anonVotingEnabled}
              onChange={(e) => setAnonVotingEnabled(e.target.checked)}
            />
            Enable anonymous voting
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Start Live Session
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
          <li
            key={item.id}
            className="flex items-center justify-between rounded border p-2 text-xs"
          >
            <div>
              <span className="font-semibold">{item.deck_id}</span> — Slide{" "}
              {item.current_slide_index}/{item.total_slides} | QR:{" "}
              <span className="font-mono">{item.qr_join_code}</span> | Status: {item.status} (v
              {item.version})
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => handleAdvanceSlide(item)}
                disabled={loading || item.current_slide_index >= item.total_slides}
                className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-50"
              >
                Next Slide
              </button>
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
