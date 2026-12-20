"use client";

import React, { useCallback, useEffect, useState } from "react";

interface SlideBranchItem {
  id: string;
  deck_id: string;
  branch_name: string;
  base_snapshot_hash: string;
  head_snapshot_hash: string;
  changed_slides_count: number;
  status: string;
  version: number;
}

interface SlideBranchDiffPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/slide-level-branching-visual-diff-history";

export function SlideBranchDiffPanel({ authToken = "", apiKey = "", baseUrl = "" }: SlideBranchDiffPanelProps) {
  const [items, setItems] = useState<SlideBranchItem[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-roadmap");
  const [branchName, setBranchName] = useState("feat/pricing-refresh");
  const [slideIndex, setSlideIndex] = useState(2);
  const [changeType, setChangeType] = useState<"added" | "modified" | "deleted">("modified");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load slide branches");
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
        headers: buildHeaders({ "Idempotency-Key": `f56-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          branch_name: branchName,
          base_ast: { deck_id: deckId, revision: 1 },
          head_ast: { deck_id: deckId, revision: 2, slide_index: slideIndex },
          diff_entries: [
            {
              slide_index: slideIndex,
              change_type: changeType,
              ast_patch: { op: "replace", path: `/slides/${slideIndex}/title` },
            },
          ],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(`Created slide branch ${branchName} with AST snapshot hashes.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleStatusTransition(item: SlideBranchItem, nextStatus: "merged" | "reverted") {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({ expected_version: item.version, status: nextStatus }),
      });
      if (!res.ok) throw new Error(`Update failed (${res.status})`);
      setStatusMsg(`Marked ${item.branch_name} as ${nextStatus}.`);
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
    <section aria-label="R30-F56 Slide-Level Branching & Visual Diff History" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F56 — Slide-Level Branching &amp; Visual Diff History</h2>
          <p className="text-sm text-gray-600">
            Git-like deck branches with immutable AST snapshot hashes and per-slide visual diff entries.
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
          Branch Name
          <input
            aria-label="Branch Name"
            value={branchName}
            onChange={(e) => setBranchName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Slide Index
          <input
            aria-label="Slide Index"
            type="number"
            min={0}
            value={slideIndex}
            onChange={(e) => setSlideIndex(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Change Type
          <select
            aria-label="Change Type"
            value={changeType}
            onChange={(e) => setChangeType(e.target.value as "added" | "modified" | "deleted")}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="added">Added</option>
            <option value="modified">Modified</option>
            <option value="deleted">Deleted</option>
          </select>
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Creating..." : "Create Branch"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No slide branches yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.branch_name}</span>{" "}
                <span className="text-gray-600">
                  ({it.changed_slides_count} changed, {it.status}, v{it.version}, head {it.head_snapshot_hash.slice(0, 8)})
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleStatusTransition(it, "merged")}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Merge
                </button>
                <button
                  type="button"
                  onClick={() => void handleStatusTransition(it, "reverted")}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Revert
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

export default SlideBranchDiffPanel;
