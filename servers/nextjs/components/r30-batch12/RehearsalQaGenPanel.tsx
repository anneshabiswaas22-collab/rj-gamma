"use client";

import React, { useCallback, useEffect, useState } from "react";

interface RehearsalSessionItem {
  id: string;
  deck_id: string;
  target_wpm: number;
  total_words: number;
  estimated_duration_min: number;
  adversarial_qa_count: number;
  private_presenter_view: boolean;
  status: string;
  version: number;
}

interface RehearsalQaGenPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/speaker-notes-pacing-qa-rehearsal-gen";

export function RehearsalQaGenPanel({ authToken = "", apiKey = "", baseUrl = "" }: RehearsalQaGenPanelProps) {
  const [items, setItems] = useState<RehearsalSessionItem[]>([]);
  const [deckId, setDeckId] = useState("deck-board-q4");
  const [targetWpm, setTargetWpm] = useState(135);
  const [speakerNotes, setSpeakerNotes] = useState(
    "Open with headline ARR growth, walk through unit economics, and close with FY guidance and risk mitigations."
  );
  const [difficulty, setDifficulty] = useState<"board" | "investor" | "technical">("board");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load rehearsal sessions");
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
        headers: buildHeaders({ "Idempotency-Key": `f59-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          target_wpm: Number(targetWpm),
          slides: [{ slide_index: 0, speaker_notes: speakerNotes }],
          qa_items: [
            {
              slide_index: 0,
              question_text: "What downside sensitivity most impacts FY margin targets?",
              suggested_answer: "Reference variable cost leverage and milestone-gated hiring controls.",
              difficulty,
            },
          ],
          private_presenter_view: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created rehearsal session with WPM pacing & adversarial Q&A bank.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: RehearsalSessionItem) {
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
      aria-label="R30-F59 Speaker-Notes, Pacing & Q&A Rehearsal"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F59 — Speaker-Notes, Pacing &amp; Q&amp;A Rehearsal Gen
          </h2>
          <p className="text-sm text-gray-600">
            Slide-synced WPM pacing timer, adversarial board/investor Q&amp;A bank, and private presenter view.
          </p>
        </div>
        <button type="button" onClick={() => void loadItems()} className="rounded border px-3 py-1 text-sm">
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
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
          Target WPM
          <input
            aria-label="Target WPM"
            type="number"
            min={60}
            max={260}
            value={targetWpm}
            onChange={(e) => setTargetWpm(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Q&amp;A Difficulty
          <select
            aria-label="Q&A Difficulty"
            value={difficulty}
            onChange={(e) => setDifficulty(e.target.value as "board" | "investor" | "technical")}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="board">Board</option>
            <option value="investor">Investor</option>
            <option value="technical">Technical</option>
          </select>
        </label>
        <label className="text-sm md:col-span-4">
          Speaker Notes
          <textarea
            aria-label="Speaker Notes"
            value={speakerNotes}
            onChange={(e) => setSpeakerNotes(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            rows={2}
            required
          />
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Generating..." : "Create Rehearsal Session"}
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
          <li className="p-3 text-sm text-gray-500">No rehearsal sessions yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.total_words} words @ {it.target_wpm} WPM ≈ {it.estimated_duration_min} min,{" "}
                  {it.adversarial_qa_count} Q&amp;A items, {it.status}, v{it.version})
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

export default RehearsalQaGenPanel;
