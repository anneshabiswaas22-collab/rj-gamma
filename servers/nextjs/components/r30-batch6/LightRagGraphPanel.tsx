"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface LightRagGraphPanelProps {
  authToken: string;
  apiKey: string;
  baseUrl?: string;
}

interface GraphEntity {
  entity_id: string;
  label: string;
  entity_type: string;
  summary: string;
  tags?: string[];
}

interface GraphEdge {
  id?: string;
  source_entity: string;
  target_entity: string;
  relation_type: string;
  weight: number;
}

interface GraphRecord {
  graph_id: string;
  tenant_id: string;
  status: string;
  version: number;
  graph_name: string;
  entity_count: number;
  edge_count: number;
  checksum_valid: boolean;
  entities: GraphEntity[];
  edges: GraphEdge[];
  created_at: string;
  updated_at: string;
}

interface RankedEntityResult {
  entity_id: string;
  label: string;
  entity_type: string;
  hop_distance: number;
  lexical_score: number;
  graph_score: number;
  hybrid_score: number;
}

interface Query2HopResponse {
  graph_id: string;
  query: string;
  seed_entities: string[];
  max_hops: number;
  degraded_fallback_used: boolean;
  latency_ms: number;
  sla_ms: number;
  sla_ok: boolean;
  ranked_entities: RankedEntityResult[];
  subgraph: {
    node_count: number;
    edge_count: number;
  };
}

interface GraphListResponse {
  items: GraphRecord[];
  count: number;
}

interface ApiErrorPayload {
  message?: string;
  code?: string;
}

const ENDPOINT_PREFIX = "/api/v2/rj_gamma/r42-lightrag-multi-hop-context-enrichment";

function makeIdempotencyKey(): string {
  return `lrg-ui-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function LightRagGraphPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: LightRagGraphPanelProps): React.ReactElement {
  const [graphs, setGraphs] = useState<GraphRecord[]>([]);
  const [selectedGraphId, setSelectedGraphId] = useState<string>("");
  const [graphName, setGraphName] = useState<string>("");
  const [sourceText, setSourceText] = useState<string>(
    "AuthService depends_on TokenStore\nApiGateway uses AuthService"
  );
  const [renameValue, setRenameValue] = useState<string>("");
  const [queryText, setQueryText] = useState<string>("AuthService");
  const [seedInput, setSeedInput] = useState<string>("");
  const [queryResult, setQueryResult] = useState<Query2HopResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const buildHeaders = useCallback(
    (extra?: Record<string, string>): Record<string, string> => ({
      "Content-Type": "application/json",
      Authorization: `Bearer ${authToken}`,
      "X-API-Key": apiKey,
      ...(extra ?? {}),
    }),
    [authToken, apiKey]
  );

  const readErrorMessage = async (res: Response): Promise<string> => {
    try {
      const payload = (await res.json()) as ApiErrorPayload;
      return payload.message ?? payload.code ?? `Request failed (${res.status})`;
    } catch {
      return `Request failed (${res.status})`;
    }
  };

  const loadGraphs = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PREFIX}`, {
        method: "GET",
        headers: buildHeaders(),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await readErrorMessage(res));
        return;
      }
      const data = (await res.json()) as GraphListResponse;
      setGraphs(data.items);
      if (data.items.length > 0 && !data.items.some((g) => g.graph_id === selectedGraphId)) {
        setSelectedGraphId(data.items[0].graph_id);
        setRenameValue(data.items[0].graph_name);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load LightRAG graphs.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, buildHeaders, selectedGraphId]);

  useEffect(() => {
    void loadGraphs();
  }, [loadGraphs]);

  const selectedGraph = graphs.find((g) => g.graph_id === selectedGraphId) ?? null;

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    const trimmedName = graphName.trim();
    if (!trimmedName) {
      setError("Graph name is required.");
      return;
    }
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PREFIX}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": makeIdempotencyKey() }),
        body: JSON.stringify({
          graph_name: trimmedName,
          source_text: sourceText,
        }),
      });
      if (!res.ok) {
        setError(await readErrorMessage(res));
        return;
      }
      const created = (await res.json()) as GraphRecord;
      setGraphName("");
      setSelectedGraphId(created.graph_id);
      setRenameValue(created.graph_name);
      setStatusMessage(`Created graph ${created.graph_name} (v${created.version}).`);
      await loadGraphs();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create graph.");
    } finally {
      setLoading(false);
    }
  };

  const handleRename = async (): Promise<void> => {
    if (!selectedGraph) {
      return;
    }
    const nextName = renameValue.trim();
    if (!nextName) {
      setError("Updated graph name cannot be empty.");
      return;
    }
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PREFIX}/${selectedGraph.graph_id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: selectedGraph.version,
          graph_name: nextName,
        }),
      });
      if (!res.ok) {
        setError(await readErrorMessage(res));
        return;
      }
      const updated = (await res.json()) as GraphRecord;
      setStatusMessage(`Updated graph to v${updated.version}.`);
      await loadGraphs();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update graph.");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (graphId: string): Promise<void> => {
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PREFIX}/${graphId}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) {
        setError(await readErrorMessage(res));
        return;
      }
      setStatusMessage(`Deleted graph ${graphId}.`);
      setQueryResult(null);
      if (selectedGraphId === graphId) {
        setSelectedGraphId("");
      }
      await loadGraphs();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete graph.");
    } finally {
      setLoading(false);
    }
  };

  const handleRun2HopQuery = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    if (!selectedGraph) {
      setError("Select a graph before running a 2-hop query.");
      return;
    }
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const seeds = seedInput
        .split(",")
        .map((s) => s.trim())
        .filter((s) => s.length > 0);
      const res = await fetch(
        `${baseUrl}${ENDPOINT_PREFIX}/${selectedGraph.graph_id}/query-2hop`,
        {
          method: "POST",
          headers: buildHeaders(),
          body: JSON.stringify({
            query: queryText.trim(),
            seed_entities: seeds,
            max_hops: 2,
            top_k: 10,
          }),
        }
      );
      if (!res.ok) {
        setError(await readErrorMessage(res));
        return;
      }
      const data = (await res.json()) as Query2HopResponse;
      setQueryResult(data);
      setStatusMessage(
        `2-hop query completed in ${data.latency_ms.toFixed(2)}ms (SLA ${data.sla_ok ? "OK" : "BREACH"}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to execute 2-hop query.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
      <header className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R42 LightRAG Multi-Hop Context Enrichment
          </h2>
          <p className="text-sm text-slate-500">
            Manage tenant-isolated entity DAGs and execute 2-hop hybrid graph queries.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadGraphs()}
          disabled={loading}
          className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh
        </button>
      </header>

      {error ? (
        <div role="alert" className="mb-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </div>
      ) : null}

      {statusMessage ? (
        <div className="mb-4 rounded border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-700">
          {statusMessage}
        </div>
      ) : null}

      <form onSubmit={(e) => void handleCreate(e)} className="mb-6 space-y-3 rounded border border-slate-200 p-4">
        <h3 className="text-sm font-semibold text-slate-800">Create Graph</h3>
        <input
          type="text"
          value={graphName}
          onChange={(e) => setGraphName(e.target.value)}
          placeholder="Graph name (e.g. Architecture Knowledge Graph)"
          className="w-full rounded border border-slate-300 px-3 py-2 text-sm"
        />
        <textarea
          value={sourceText}
          onChange={(e) => setSourceText(e.target.value)}
          rows={3}
          placeholder="Entity relations (e.g. ServiceA depends_on ServiceB)"
          className="w-full rounded border border-slate-300 px-3 py-2 text-sm font-mono"
        />
        <button
          type="submit"
          disabled={loading}
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          Create LightRAG Graph
        </button>
      </form>

      <div className="mb-6 space-y-2">
        <h3 className="text-sm font-semibold text-slate-800">Graphs ({graphs.length})</h3>
        {graphs.length === 0 ? (
          <p className="text-sm text-slate-500">No LightRAG graphs found for this tenant.</p>
        ) : (
          <ul className="divide-y divide-slate-200 rounded border border-slate-200">
            {graphs.map((g) => (
              <li
                key={g.graph_id}
                className={`flex items-center justify-between p-3 text-sm ${
                  g.graph_id === selectedGraphId ? "bg-slate-50" : "bg-white"
                }`}
              >
                <button
                  type="button"
                  onClick={() => {
                    setSelectedGraphId(g.graph_id);
                    setRenameValue(g.graph_name);
                  }}
                  className="text-left"
                >
                  <span className="font-medium text-slate-900">{g.graph_name}</span>
                  <span className="ml-2 text-xs text-slate-500">
                    v{g.version} · {g.entity_count} entities · {g.edge_count} edges
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(g.graph_id)}
                  disabled={loading}
                  className="rounded border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {selectedGraph ? (
        <div className="space-y-4 rounded border border-slate-200 p-4">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              className="flex-1 rounded border border-slate-300 px-3 py-1.5 text-sm"
            />
            <button
              type="button"
              onClick={() => void handleRename()}
              disabled={loading}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Update Name (v{selectedGraph.version})
            </button>
          </div>

          <form onSubmit={(e) => void handleRun2HopQuery(e)} className="space-y-3 border-t border-slate-200 pt-4">
            <h3 className="text-sm font-semibold text-slate-800">2-Hop Hybrid Query</h3>
            <input
              type="text"
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="Query text"
              className="w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <input
              type="text"
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
              placeholder="Optional comma-separated seed entities"
              className="w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <button
              type="submit"
              disabled={loading}
              className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              Run 2-Hop Query
            </button>
          </form>

          {queryResult ? (
            <div className="mt-4 rounded bg-slate-50 p-3 text-sm">
              <div className="mb-2 flex items-center justify-between text-xs text-slate-600">
                <span>
                  Subgraph: {queryResult.subgraph.node_count} nodes / {queryResult.subgraph.edge_count} edges
                </span>
                <span>
                  {queryResult.latency_ms.toFixed(2)}ms (SLA &lt; {queryResult.sla_ms}ms)
                </span>
              </div>
              <ul className="space-y-1">
                {queryResult.ranked_entities.map((item) => (
                  <li key={item.entity_id} className="flex justify-between rounded bg-white px-2.5 py-1.5">
                    <span>
                      <strong>{item.entity_id}</strong> ({item.hop_distance}h)
                    </span>
                    <span className="text-xs text-slate-500">
                      hybrid {item.hybrid_score.toFixed(3)} (lex {item.lexical_score.toFixed(2)}, graph{" "}
                      {item.graph_score.toFixed(2)})
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
