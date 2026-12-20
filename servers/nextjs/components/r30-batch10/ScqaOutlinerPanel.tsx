"use client";

import React, { useCallback, useEffect, useState } from "react";

interface ScqaOutlineItem {
  id: string;
  deck_title: string;
  deck_mode: "scqa_minto" | "board_memo" | "sales_pitch" | "freeform";
  acceptance_score_pct: number;
  status: string;
  version: number;
}

interface Props {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/executive-narrative-scqa-pyramid-outliner";

export function ScqaOutlinerPanel({ authToken = "", apiKey = "", baseUrl = "" }: Props) {
  const [items, setItems] = useState<ScqaOutlineItem[]>([]);
  const [deckTitle, setDeckTitle] = useState("Q1 Board Growth Strategy");
  const [deckMode, setDeckMode] = useState<ScqaOutlineItem["deck_mode"]>("scqa_minto");
  const [situation, setSituation] = useState("Enterprise ARR grew 28% YoY in FY26.");
  const [complication, setComplication] = useState("Mid-market churn rose 4.2 points in Q4.");
  const [question, setQuestion] = useState("How do we sustain net retention above 120%?");
  const [answer, setAnswer] = useState("Prioritize automated onboarding and proactive QBRs.");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load SCQA outlines");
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
        headers: buildHeaders({ "Idempotency-Key": `f46-${Date.now()}` }),
        body: JSON.stringify({
          deck_title: deckTitle,
          deck_mode: deckMode,
          situation,
          complication,
          question,
          answer,
          action_titles: [
            "Expand automated onboarding across all mid-market cohorts",
            "Launch quarterly executive value reviews before renewal",
          ],
          nodes: [
            {
              node_key: "root-answer",
              parent_key: null,
              action_title: "Prioritize automated onboarding and proactive QBRs",
              pillar: "answer",
            },
            {
              node_key: "sit-1",
              parent_key: "root-answer",
              action_title: "Sustain enterprise ARR expansion momentum",
              pillar: "situation",
            },
          ],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created SCQA pyramid outline.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: ScqaOutlineItem) {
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
      aria-label="R30-F46 Executive Narrative & SCQA Pyramid Outliner"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F46 — Executive Narrative &amp; SCQA Pyramid Outliner
          </h2>
          <p className="text-sm text-gray-600">
            Minto/SCQA outline builder with verb-led action-title discipline and DAG validation.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="text-sm">
          Deck Title
          <input
            aria-label="Deck Title"
            value={deckTitle}
            onChange={(e) => setDeckTitle(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Deck Mode
          <select
            aria-label="Deck Mode"
            value={deckMode}
            onChange={(e) => setDeckMode(e.target.value as ScqaOutlineItem["deck_mode"])}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="scqa_minto">SCQA Minto</option>
            <option value="board_memo">Board Memo</option>
            <option value="sales_pitch">Sales Pitch</option>
            <option value="freeform">Freeform</option>
          </select>
        </label>
        <label className="text-sm">
          Situation
          <input
            aria-label="Situation"
            value={situation}
            onChange={(e) => setSituation(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Complication
          <input
            aria-label="Complication"
            value={complication}
            onChange={(e) => setComplication(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Question
          <input
            aria-label="Question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Answer
          <input
            aria-label="Answer"
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <div className="md:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Generating..." : "Create SCQA Outline"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No SCQA outlines created yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deck_title}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_mode}, {it.status}, score: {it.acceptance_score_pct}%, v{it.version})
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

export default ScqaOutlinerPanel;
