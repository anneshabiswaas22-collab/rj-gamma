"use client";

import React, { useCallback, useState } from "react";

export interface DocTranscriptIngestPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type SourceType = "pdf" | "docx" | "meeting_transcript";

interface IngestPipelineRecord {
  id: string;
  deck_id: string;
  source_type: SourceType;
  source_filename: string;
  source_sha256: string;
  ephemeral_retention: boolean;
  slide_count: number;
  citation_anchor_count: number;
  status: string;
  version: number;
}

export function DocTranscriptIngestPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: DocTranscriptIngestPanelProps) {
  const [items, setItems] = useState<IngestPipelineRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-q1-kickoff");
  const [sourceType, setSourceType] = useState<SourceType>("pdf");
  const [sourceFilename, setSourceFilename] = useState("board-briefing.pdf");
  const [rawText, setRawText] = useState(
    "Executive Summary\nARR reached $18.4M with 124% enterprise net retention."
  );
  const [ephemeralRetention, setEphemeralRetention] = useState(true);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f69/ingest-pipelines`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} ingest pipeline(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f69-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          source_type: sourceType,
          source_filename: sourceFilename,
          ephemeral_retention: ephemeralRetention,
          raw_chunks: [
            {
              citation_ref: `${sourceType}:chunk-1`,
              text: rawText,
            },
          ],
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Ingested ${created.id}: ${created.slide_count} slide(s), ${created.citation_anchor_count} citation anchor(s).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted ingest pipeline ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f69-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f69-heading" className="text-lg font-semibold">
            R30-F69: PDF / DOCX / Meeting-Transcript-to-Deck Ingest
          </h2>
          <p className="text-xs text-gray-600">
            Deterministically distill raw documents or transcripts into cited slide nodes with ephemeral SHA-256 hashing.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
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
          Source Type
          <select
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as SourceType)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="meeting_transcript">Meeting Transcript</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Source Filename
          <input
            value={sourceFilename}
            onChange={(e) => setSourceFilename(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium md:col-span-3">
          Source Text Chunk
          <textarea
            value={rawText}
            onChange={(e) => setRawText(e.target.value)}
            rows={3}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="flex items-center gap-2 text-xs font-medium md:col-span-2">
          <input
            type="checkbox"
            checked={ephemeralRetention}
            onChange={(e) => setEphemeralRetention(e.target.checked)}
          />
          Ephemeral raw-source retention (store SHA-256 hash only)
        </label>
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Ingest &amp; Distill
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
              <span className="font-semibold">{item.source_filename}</span> ({item.source_type}) —{" "}
              {item.slide_count} slides, {item.citation_anchor_count} citations, v{item.version}
            </div>
            <button
              type="button"
              onClick={() => handleDelete(item.id)}
              className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
