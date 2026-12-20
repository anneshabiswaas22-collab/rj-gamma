"use client";

import React, { useCallback, useState } from "react";

export interface HybridSearchPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface SearchCheckpoint {
  resource_id: string;
  checkpoint_id: string;
  index_name: string;
  status: string;
  version: number;
  document_count: number;
  embedding_dim: number;
  quantization: string;
  audit_checksum: string;
  checksum_valid: boolean;
  degraded_fallback: boolean;
}

interface RankedSearchResult {
  rank: number;
  doc_id: string;
  doc_key: string;
  title: string;
  body_snippet: string;
  bm25_score: number;
  bm25_rank: number;
  vector_score: number;
  vector_rank: number | null;
  rrf_score: number;
}

interface HybridQueryResponse {
  checkpoint_id: string;
  index_name: string;
  query: string;
  mode: string;
  degraded_fallback: boolean;
  rrf_k: number;
  latency_ms: number;
  sla_p95_ms: number;
  sla_within_45ms_p95: boolean;
  total_indexed_docs: number;
  results: RankedSearchResult[];
}

const DEFAULT_SAMPLE_DOCS = JSON.stringify(
  [
    {
      doc_key: "deck-q4-arr",
      title: "Q4 ARR Board Deck",
      body_text: "Annual recurring revenue growth, net dollar retention, and enterprise pipeline summary.",
    },
    {
      doc_key: "deck-hybrid-rag",
      title: "Hybrid Search Architecture",
      body_text: "Okapi BM25 lexical scoring fused with quantized 8-bit cosine ANN embeddings via RRF.",
    },
    {
      doc_key: "deck-security-soc2",
      title: "SOC2 Security Controls",
      body_text: "Zero-trust tenant isolation, HMAC audit checksums, and fail-closed RBAC middleware.",
    },
  ],
  null,
  2
);

export function HybridSearchPanel({
  apiBaseUrl = "/api/v2/rj_gamma/r24-hybrid-lexical-vector-search-adapter",
  authToken,
  apiKey,
}: HybridSearchPanelProps) {
  const [indexName, setIndexName] = useState("presenton-decks-v1");
  const [docsJson, setDocsJson] = useState(DEFAULT_SAMPLE_DOCS);
  const [checkpoint, setCheckpoint] = useState<SearchCheckpoint | null>(null);
  const [queryText, setQueryText] = useState("BM25 quantized cosine RRF search");
  const [topK, setTopK] = useState(5);
  const [lexicalOnly, setLexicalOnly] = useState(false);
  const [queryResult, setQueryResult] = useState<HybridQueryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f14-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      if (lexicalOnly) {
        headers["X-Simulate-Vector-Degradation"] = "true";
      }
      return headers;
    },
    [authToken, apiKey, lexicalOnly]
  );

  const handleSyncCheckpoint = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const documents = JSON.parse(docsJson);
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({ index_name: indexName, documents }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Sync failed (${res.status})`);
      } else {
        setCheckpoint(body as SearchCheckpoint);
        setQueryResult(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid documents JSON or network error");
    } finally {
      setLoading(false);
    }
  };

  const handleQuery = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!checkpoint) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${checkpoint.checkpoint_id}/query`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ query: queryText, top_k: topK, lexical_only: lexicalOnly }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Query failed (${res.status})`);
      } else {
        setQueryResult(body as HybridQueryResponse);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleArchive = async () => {
    if (!checkpoint) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${checkpoint.checkpoint_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: checkpoint.version, status: "ARCHIVED" }),
      });
      const body = await res.json();
      if (!res.ok) setError(body.message || `Archive failed (${res.status})`);
      else setCheckpoint(body as SearchCheckpoint);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!checkpoint) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${checkpoint.checkpoint_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setCheckpoint(null);
        setQueryResult(null);
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f14-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 id="r30-f14-heading" className="text-lg font-semibold text-slate-900">
            R30-F14: Hybrid Lexical-Vector Search Adapter
          </h2>
          <p className="text-sm text-slate-600">
            BM25 (k1=1.5, b=0.75) fused with quantized 8-bit cosine ANN via RRF (k=60), &lt;45ms P95 SLA.
          </p>
        </div>
        {checkpoint && (
          <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700">
            {checkpoint.status} · v{checkpoint.version}
          </span>
        )}
      </div>

      <form onSubmit={handleSyncCheckpoint} className="space-y-3">
        <div>
          <label htmlFor="f14-index-name" className="block text-sm font-medium text-slate-700">
            Index Name
          </label>
          <input
            id="f14-index-name"
            type="text"
            value={indexName}
            onChange={(e) => setIndexName(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
            required
          />
        </div>
        <div>
          <label htmlFor="f14-docs-json" className="block text-sm font-medium text-slate-700">
            Documents JSON
          </label>
          <textarea
            id="f14-docs-json"
            rows={5}
            value={docsJson}
            onChange={(e) => setDocsJson(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 p-2 font-mono text-xs text-slate-900"
            required
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Syncing..." : "Sync Search Checkpoint"}
          </button>
          {checkpoint && (
            <>
              <button
                type="button"
                onClick={handleArchive}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700 hover:bg-amber-50"
              >
                Archive (v{checkpoint.version})
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50"
              >
                Delete Checkpoint
              </button>
            </>
          )}
        </div>
      </form>

      {checkpoint && (
        <form onSubmit={handleQuery} className="mt-6 space-y-3 border-t border-slate-200 pt-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <div className="sm:col-span-2">
              <label htmlFor="f14-query" className="block text-xs font-medium text-slate-700">
                Hybrid Search Query
              </label>
              <input
                id="f14-query"
                type="text"
                value={queryText}
                onChange={(e) => setQueryText(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
                required
              />
            </div>
            <div>
              <label htmlFor="f14-topk" className="block text-xs font-medium text-slate-700">
                Top K
              </label>
              <input
                id="f14-topk"
                type="number"
                min={1}
                max={100}
                value={topK}
                onChange={(e) => setTopK(Number(e.target.value) || 5)}
                className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
              />
            </div>
            <div className="flex items-end pb-2">
              <label className="flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={lexicalOnly}
                  onChange={(e) => setLexicalOnly(e.target.checked)}
                  className="rounded border-slate-300"
                />
                Lexical-only fallback
              </label>
            </div>
          </div>
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {loading ? "Searching..." : "Run Hybrid Query"}
          </button>
        </form>
      )}

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {queryResult && (
        <div className="mt-4 space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>
              Mode: <strong className="font-mono text-slate-900">{queryResult.mode}</strong> | RRF k=
              {queryResult.rrf_k} | Docs: {queryResult.total_indexed_docs}
            </span>
            <span
              className={
                queryResult.sla_within_45ms_p95
                  ? "font-medium text-emerald-700"
                  : "font-medium text-amber-700"
              }
            >
              Latency: {queryResult.latency_ms}ms (SLA &lt;{queryResult.sla_p95_ms}ms)
            </span>
          </div>
          <ul className="space-y-2">
            {queryResult.results.map((item) => (
              <li key={item.doc_id} className="rounded-md border border-slate-200 bg-white p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-slate-900">
                    #{item.rank} {item.title}
                  </span>
                  <span className="font-mono text-xs text-slate-600">
                    RRF {item.rrf_score.toFixed(6)} · BM25 {item.bm25_score.toFixed(3)} · ANN{" "}
                    {item.vector_score.toFixed(3)}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-600">{item.body_snippet}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export default HybridSearchPanel;
