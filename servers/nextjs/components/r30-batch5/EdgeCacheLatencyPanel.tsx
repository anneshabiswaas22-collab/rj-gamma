"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface EdgeCacheLatencyPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface EdgeCachePolicyResult {
  policy_id: string;
  origin_path: string;
  status: string;
  version: number;
  ttl_seconds: number;
  swr_seconds: number;
  cache_key: string;
  etag: string;
  cache_control: string;
  surrogate_keys: string[];
  edge_latency_ms: number;
  edge_sla_budget_ms: number;
  edge_sla_ok: boolean;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/edge-caching-streaming-latency-optimization";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): EdgeCachePolicyResult[] {
  if (Array.isArray(payload)) return payload as EdgeCachePolicyResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as EdgeCachePolicyResult[];
    if (Array.isArray(obj.data)) return obj.data as EdgeCachePolicyResult[];
    if (Array.isArray(obj.results)) return obj.results as EdgeCachePolicyResult[];
  }
  return [];
}

export function EdgeCacheLatencyPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: EdgeCacheLatencyPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [originPath, setOriginPath] = useState("/api/v2/decks/public");
  const [ttlSeconds, setTtlSeconds] = useState("60");
  const [swrSeconds, setSwrSeconds] = useState("300");
  const [surrogateKeys, setSurrogateKeys] = useState("decks-public");
  const [policies, setPolicies] = useState<EdgeCachePolicyResult[]>([]);
  const [policy, setPolicy] = useState<EdgeCachePolicyResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f21-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadPolicies = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "GET",
        credentials: "include",
        headers: buildHeaders(false),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Load failed (${res.status})`));
        return;
      }
      const list = extractList(body);
      setPolicies(list);
      if (list.length > 0) {
        setPolicy((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadPolicies();
    }
  }, [authToken, apiKey, loadPolicies]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const parsedKeys = surrogateKeys
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean);
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          origin_path: originPath,
          ttl_seconds: Number(ttlSeconds) || 0,
          swr_seconds: Number(swrSeconds) || 0,
          surrogate_keys: parsedKeys,
          streaming_enabled: true,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as EdgeCachePolicyResult;
        setPolicy(created);
        setPolicies((prev) => [created, ...prev.filter((item) => item.policy_id !== created.policy_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handlePurge = async () => {
    if (!policy) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${policy.policy_id}/purge`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          surrogate_keys: policy.surrogate_keys,
          reason: "operator_purge",
        }),
      });
      const body: unknown = await res.json();
      if (res.ok && body && typeof body === "object" && "policy" in body) {
        const updated = (body as { policy: EdgeCachePolicyResult }).policy;
        setPolicy(updated);
        setPolicies((prev) => prev.map((item) => (item.policy_id === updated.policy_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Purge failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleBumpTtl = async () => {
    if (!policy) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${policy.policy_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: policy.version,
          ttl_seconds: policy.ttl_seconds + 60,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as EdgeCachePolicyResult;
        setPolicy(updated);
        setPolicies((prev) => prev.map((item) => (item.policy_id === updated.policy_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Update failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!policy) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${policy.policy_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = policy.policy_id;
        setPolicies((prev) => prev.filter((item) => item.policy_id !== deletedId));
        setPolicy(null);
        await loadPolicies();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f21-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f21-heading" className="text-lg font-semibold text-slate-900">
        R30-F21: Edge Caching, Streaming &amp; Latency Optimization
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic SHA-256 cache keys, strong ETags, stale-while-revalidate directives, surrogate-key purging, and &lt;40ms edge latency SLA checks.
      </p>
      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
          <div className="sm:col-span-2">
            <label htmlFor="f21-origin-path" className="block text-xs font-medium text-slate-700">Origin Path</label>
            <input
              id="f21-origin-path"
              value={originPath}
              onChange={(e) => setOriginPath(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f21-ttl" className="block text-xs font-medium text-slate-700">TTL (s)</label>
            <input
              id="f21-ttl"
              type="number"
              min={0}
              value={ttlSeconds}
              onChange={(e) => setTtlSeconds(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f21-swr" className="block text-xs font-medium text-slate-700">SWR (s)</label>
            <input
              id="f21-swr"
              type="number"
              min={0}
              value={swrSeconds}
              onChange={(e) => setSwrSeconds(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>
        <div>
          <label htmlFor="f21-surrogates" className="block text-xs font-medium text-slate-700">Surrogate Keys (comma-separated)</label>
          <input
            id="f21-surrogates"
            value={surrogateKeys}
            onChange={(e) => setSurrogateKeys(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Working..." : "Create Cache Policy"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadPolicies()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({policies.length})
            </button>
          )}
          {policy && (
            <>
              <button type="button" onClick={handlePurge} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Purge Surrogate Keys
              </button>
              <button type="button" onClick={handleBumpTtl} disabled={loading} className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700">
                +60s TTL (v{policy.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Archive Policy
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {policies.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {policies.map((item) => (
            <button
              key={item.policy_id}
              type="button"
              onClick={() => setPolicy(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                policy?.policy_id === item.policy_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.origin_path} ({item.status})
            </button>
          ))}
        </div>
      )}
      {policy && (
        <div className="mt-4 space-y-1 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {policy.origin_path} — <span className="font-mono">{policy.status}</span> (v{policy.version})
          </div>
          <div className="font-mono text-xs text-slate-700">Cache-Control: {policy.cache_control}</div>
          <div className="font-mono text-xs text-slate-600">ETag: {policy.etag}</div>
          <div className="font-mono text-xs text-slate-600">Key: {policy.cache_key}</div>
          <div className="text-xs text-slate-600">
            Edge Latency: {policy.edge_latency_ms}ms / {policy.edge_sla_budget_ms}ms ({policy.edge_sla_ok ? "SLA OK" : "SLA BREACH"})
          </div>
        </div>
      )}
    </section>
  );
}

export default EdgeCacheLatencyPanel;
