"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface CiQualitySuitePanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface CiSnapshotResult {
  snapshot_id: string;
  suite_name: string;
  status: string;
  version: number;
  breaking_drift_count: number;
  idor_violations_count: number;
  pipeline_runtime_seconds: number;
  sla_within_8_min: boolean;
  findings: Array<{ finding_type: string; severity: string; path_key: string; detail: string }>;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/automated-contract-load-regression-ci-suite";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): CiSnapshotResult[] {
  if (Array.isArray(payload)) return payload as CiSnapshotResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as CiSnapshotResult[];
    if (Array.isArray(obj.data)) return obj.data as CiSnapshotResult[];
    if (Array.isArray(obj.results)) return obj.results as CiSnapshotResult[];
  }
  return [];
}

export function CiQualitySuitePanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: CiQualitySuitePanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [suiteName, setSuiteName] = useState("nightly-contract-regression");
  const [runtimeSec, setRuntimeSec] = useState("145");
  const [snapshots, setSnapshots] = useState<CiSnapshotResult[]>([]);
  const [snapshot, setSnapshot] = useState<CiSnapshotResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f15-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadSnapshots = useCallback(async () => {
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
      setSnapshots(list);
      if (list.length > 0) {
        setSnapshot((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadSnapshots();
    }
  }, [authToken, apiKey, loadSnapshots]);

  const handleRunSuite = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          suite_name: suiteName,
          baseline_schema: { "/v2/decks.id": "string", "/v2/decks.version": "integer" },
          candidate_schema: { "/v2/decks.id": "string", "/v2/decks.version": "integer" },
          idor_probes: [
            { endpoint: "/v2/decks/1", owner_tenant: "tenant-a", attacker_tenant: "tenant-b", observed_status_code: 404 },
          ],
          pipeline_runtime_seconds: Number(runtimeSec) || 145,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `CI evaluation failed (${res.status})`));
      } else {
        const created = body as CiSnapshotResult;
        setSnapshot(created);
        setSnapshots((prev) => [created, ...prev.filter((item) => item.snapshot_id !== created.snapshot_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleWaive = async () => {
    if (!snapshot) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${snapshot.snapshot_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: snapshot.version, status: "WAIVED", waiver_reason: "UI reviewer waiver" }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as CiSnapshotResult;
        setSnapshot(updated);
        setSnapshots((prev) => prev.map((item) => (item.snapshot_id === updated.snapshot_id ? updated : item)));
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
    if (!snapshot) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${snapshot.snapshot_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = snapshot.snapshot_id;
        setSnapshots((prev) => prev.filter((item) => item.snapshot_id !== deletedId));
        setSnapshot(null);
        await loadSnapshots();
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
    <section aria-labelledby="r30-f15-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f15-heading" className="text-lg font-semibold text-slate-900">
        R30-F15: Automated Contract, Load &amp; Regression CI Suite
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        OpenAPI/Pact schema drift detection, property-based IDOR fuzzing, and 8-minute pipeline SLA enforcement.
      </p>
      <form onSubmit={handleRunSuite} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="f15-suite-name" className="block text-xs font-medium text-slate-700">Suite Name</label>
            <input id="f15-suite-name" value={suiteName} onChange={(e) => setSuiteName(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f15-runtime" className="block text-xs font-medium text-slate-700">Pipeline Runtime (seconds)</label>
            <input id="f15-runtime" type="number" min={1} max={3600} value={runtimeSec} onChange={(e) => setRuntimeSec(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Evaluating..." : "Run Contract & IDOR Gate"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadSnapshots()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({snapshots.length})
            </button>
          )}
          {snapshot && (
            <>
              <button type="button" onClick={handleWaive} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Waive (v{snapshot.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Archive Snapshot
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {snapshots.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {snapshots.map((item) => (
            <button
              key={item.snapshot_id}
              type="button"
              onClick={() => setSnapshot(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                snapshot?.snapshot_id === item.snapshot_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.suite_name} ({item.status})
            </button>
          ))}
        </div>
      )}
      {snapshot && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">{snapshot.suite_name} — <span className="font-mono">{snapshot.status}</span></div>
          <div className="mt-1 text-xs text-slate-600">
            Breaking Drift: {snapshot.breaking_drift_count} | IDOR Violations: {snapshot.idor_violations_count} | Runtime: {snapshot.pipeline_runtime_seconds}s ({snapshot.sla_within_8_min ? "SLA OK" : "SLA BREACH"})
          </div>
        </div>
      )}
    </section>
  );
}

export default CiQualitySuitePanel;
