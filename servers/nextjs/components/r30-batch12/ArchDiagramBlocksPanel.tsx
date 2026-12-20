"use client";

import React, { useCallback, useEffect, useState } from "react";

interface ArchDiagramItem {
  id: string;
  deck_id: string;
  slide_index: number;
  dialect: string;
  node_count: number;
  ooxml_vector_ready: boolean;
  status: string;
  version: number;
}

interface ArchDiagramBlocksPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/native-mermaid-plantuml-arch-diagram-blocks";

export function ArchDiagramBlocksPanel({ authToken = "", apiKey = "", baseUrl = "" }: ArchDiagramBlocksPanelProps) {
  const [items, setItems] = useState<ArchDiagramItem[]>([]);
  const [deckId, setDeckId] = useState("deck-sys-arch");
  const [dialect, setDialect] = useState("mermaid");
  const [sourceDsl, setSourceDsl] = useState("graph LR\n  API --> Auth\n  Auth --> Postgres");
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load diagram blocks");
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
        headers: buildHeaders({ "Idempotency-Key": `f60-${Date.now()}` }),
        body: JSON.stringify({
          deck_id: deckId,
          slide_index: 1,
          dialect,
          source_dsl: sourceDsl,
          emit_ooxml_vector: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Rendered vector SVG & OOXML architecture diagram block.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: ArchDiagramItem) {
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
    <section aria-label="R30-F60 Native Mermaid, PlantUML & Arch-Diagram Blocks" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F60 — Native Mermaid, PlantUML &amp; Arch-Diagram Blocks</h2>
          <p className="text-sm text-gray-600">
            Vector SVG diagram renderer compiled to native OOXML for engineering and architecture decks.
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
          Dialect
          <select
            aria-label="Dialect"
            value={dialect}
            onChange={(e) => setDialect(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="mermaid">Mermaid</option>
            <option value="plantuml">PlantUML</option>
            <option value="c4_arch">C4 Architecture</option>
          </select>
        </label>
        <label className="text-sm md:col-span-3">
          Diagram DSL
          <textarea
            aria-label="Diagram DSL"
            value={sourceDsl}
            onChange={(e) => setSourceDsl(e.target.value)}
            rows={3}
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
            {busy ? "Rendering..." : "Render Vector Diagram"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No architecture diagram blocks yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.dialect.toUpperCase()}</span>{" "}
                <span className="text-gray-600">
                  ({it.deck_id} slide {it.slide_index}, {it.node_count} nodes, OOXML={String(it.ooxml_vector_ready)}, {it.status}, v{it.version})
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

export default ArchDiagramBlocksPanel;
