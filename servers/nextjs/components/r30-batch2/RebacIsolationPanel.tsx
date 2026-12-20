"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface RebacPolicySummary {
  policy_id: string;
  tenant_id: string;
  status: string;
  version: number;
  tuple_count: number;
  degraded_fallback_used: boolean;
  audit_checksum: string;
  outbox_event_count?: number;
  spec: {
    policy_name: string;
    namespace: string;
    max_traversal_depth?: number;
    strict_tenant_boundary?: boolean;
  };
  created_at: string;
  updated_at: string;
}

export interface RebacCheckOutcome {
  policy_id: string;
  tenant_id: string;
  allowed: boolean;
  reason: string;
  witness_path: string[];
  visited_nodes: number;
  max_depth_reached: number;
  cycle_detected: boolean;
  depth_exceeded: boolean;
  degraded_fallback_used: boolean;
  circuit_breaker_open?: boolean;
  server_latency_ms: number;
}

export interface RebacIsolationPanelProps {
  apiBasePath?: string;
  authToken?: string;
  apiKey?: string;
  initialPolicies?: RebacPolicySummary[];
  onPolicyCreated?: (policy: RebacPolicySummary) => void;
  onCheckEvaluated?: (outcome: RebacCheckOutcome) => void;
}

const DEFAULT_BASE_PATH = "/api/v2/rj_gamma/r22-authzed-rebac-tenant-isolation";

export function RebacIsolationPanel({
  apiBasePath = DEFAULT_BASE_PATH,
  authToken,
  apiKey,
  initialPolicies = [],
  onPolicyCreated,
  onCheckEvaluated,
}: RebacIsolationPanelProps) {
  const [policies, setPolicies] = useState<RebacPolicySummary[]>(initialPolicies);
  const [selectedPolicyId, setSelectedPolicyId] = useState<string>(
    initialPolicies[0]?.policy_id ?? ""
  );
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Policy creation form state
  const [policyName, setPolicyName] = useState<string>("Workspace ReBAC Policy");
  const [namespace, setNamespace] = useState<string>("deck");
  const [seedObjectId, setSeedObjectId] = useState<string>("deck-101");
  const [seedRelation, setSeedRelation] = useState<string>("editor");
  const [seedSubject, setSeedSubject] = useState<string>("user:alice");

  // Permission check form state
  const [checkObjectType, setCheckObjectType] = useState<string>("deck");
  const [checkObjectId, setCheckObjectId] = useState<string>("deck-101");
  const [checkRelation, setCheckRelation] = useState<string>("viewer");
  const [checkSubject, setCheckSubject] = useState<string>("user:alice");
  const [checkOutcome, setCheckOutcome] = useState<RebacCheckOutcome | null>(null);

  const buildHeaders = useCallback(
    (extra?: Record<string, string>): HeadersInit => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(extra ?? {}),
      };
      if (authToken) {
        headers.Authorization = `Bearer ${authToken}`;
    if (apiKey) { headers["X-API-Key"] = apiKey; }
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const refreshPolicies = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(apiBasePath, {
        method: "GET",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.message || `Failed to load ReBAC policies (${res.status})`);
      }
      const data = await res.json();
      const items: RebacPolicySummary[] = Array.isArray(data?.items) ? data.items : [];
      setPolicies(items);
      if (items.length > 0 && !selectedPolicyId) {
        setSelectedPolicyId(items[0].policy_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load ReBAC policies.");
    } finally {
      setLoading(false);
    }
  }, [apiBasePath, buildHeaders, selectedPolicyId]);

  useEffect(() => {
    if (initialPolicies.length === 0) {
      void refreshPolicies();
    }
  }, [initialPolicies.length, refreshPolicies]);

  const handleCreatePolicy = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const idempotencyKey = `ui-f09-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(apiBasePath, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": idempotencyKey }),
        credentials: "include",
        body: JSON.stringify({
          spec: {
            policy_name: policyName.trim(),
            namespace: namespace.trim(),
            tuples: [
              {
                object_type: namespace.trim(),
                object_id: seedObjectId.trim(),
                relation: seedRelation.trim(),
                subject_id: seedSubject.trim(),
              },
            ],
            strict_tenant_boundary: true,
          },
          target_status: "ENFORCED",
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message || `Policy creation failed (${res.status})`);
      }
      const created = body as RebacPolicySummary;
      setPolicies((prev) => [created, ...prev.filter((p) => p.policy_id !== created.policy_id)]);
      setSelectedPolicyId(created.policy_id);
      onPolicyCreated?.(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create ReBAC policy.");
    } finally {
      setLoading(false);
    }
  };

  const handleCheckPermission = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedPolicyId) {
      setError("Select or create a ReBAC policy first.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBasePath}/${encodeURIComponent(selectedPolicyId)}/check`, {
        method: "POST",
        headers: buildHeaders(),
        credentials: "include",
        body: JSON.stringify({
          object_type: checkObjectType.trim(),
          object_id: checkObjectId.trim(),
          relation: checkRelation.trim(),
          subject_id: checkSubject.trim(),
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message || `Permission check failed (${res.status})`);
      }
      const outcome = body as RebacCheckOutcome;
      setCheckOutcome(outcome);
      onCheckEvaluated?.(outcome);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Permission check failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleDeletePolicy = async (policyId: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBasePath}/${encodeURIComponent(policyId)}`, {
        method: "DELETE",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.message || `Delete failed (${res.status})`);
      }
      setPolicies((prev) => {
        const next = prev.filter((p) => p.policy_id !== policyId);
        if (selectedPolicyId === policyId) {
          setSelectedPolicyId(next[0]?.policy_id ?? "");
        }
        return next;
      });
      if (checkOutcome?.policy_id === policyId) {
        setCheckOutcome(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete ReBAC policy.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-label="Authzed ReBAC & Tenant Isolation Control Panel"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-6"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F09 Authzed ReBAC &amp; Tenant Isolation
          </h2>
          <p className="text-xs text-slate-500">
            Cycle-safe bounded BFS tuple evaluation, HMAC audit chain, and strict tenant boundaries.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void refreshPolicies()}
          disabled={loading}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Syncing..." : "Refresh Policies"}
        </button>
      </header>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-700"
        >
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <form
          onSubmit={handleCreatePolicy}
          className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/60 p-4"
        >
          <h3 className="text-sm font-semibold text-slate-800">Create ReBAC Policy</h3>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="text-xs text-slate-600">
              Policy Name
              <input
                type="text"
                value={policyName}
                onChange={(e) => setPolicyName(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Object Type / Namespace
              <input
                type="text"
                value={namespace}
                onChange={(e) => setNamespace(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Object ID
              <input
                type="text"
                value={seedObjectId}
                onChange={(e) => setSeedObjectId(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Relation
              <input
                type="text"
                value={seedRelation}
                onChange={(e) => setSeedRelation(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
          </div>
          <label className="block text-xs text-slate-600">
            Subject ID
            <input
              type="text"
              value={seedSubject}
              onChange={(e) => setSeedSubject(e.target.value)}
              required
              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
            />
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Create Enforced Policy
          </button>
        </form>

        <form
          onSubmit={handleCheckPermission}
          className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/60 p-4"
        >
          <h3 className="text-sm font-semibold text-slate-800">Evaluate check_permission (BFS)</h3>
          <label className="block text-xs text-slate-600">
            Active Policy
            <select
              value={selectedPolicyId}
              onChange={(e) => setSelectedPolicyId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
            >
              <option value="">-- Select Policy --</option>
              {policies.map((p) => (
                <option key={p.policy_id} value={p.policy_id}>
                  {p.spec.policy_name} ({p.policy_id} · v{p.version})
                </option>
              ))}
            </select>
          </label>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="text-xs text-slate-600">
              Object Type
              <input
                type="text"
                value={checkObjectType}
                onChange={(e) => setCheckObjectType(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Object ID
              <input
                type="text"
                value={checkObjectId}
                onChange={(e) => setCheckObjectId(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Relation
              <input
                type="text"
                value={checkRelation}
                onChange={(e) => setCheckRelation(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
            <label className="text-xs text-slate-600">
              Subject ID
              <input
                type="text"
                value={checkSubject}
                onChange={(e) => setCheckSubject(e.target.value)}
                required
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
              />
            </label>
          </div>
          <button
            type="submit"
            disabled={loading || !selectedPolicyId}
            className="rounded-md bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            Run Permission Check
          </button>

          {checkOutcome && (
            <div
              data-testid="rebac-check-outcome"
              className={`rounded-md border p-3 text-xs ${
                checkOutcome.allowed
                  ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                  : "border-amber-200 bg-amber-50 text-amber-900"
              }`}
            >
              <div className="flex items-center justify-between font-semibold">
                <span>{checkOutcome.allowed ? "ALLOWED" : "DENIED"}</span>
                <span>{checkOutcome.server_latency_ms.toFixed(2)} ms</span>
              </div>
              <p className="mt-1">Reason: {checkOutcome.reason}</p>
              <p>
                Visited: {checkOutcome.visited_nodes} · Max Depth: {checkOutcome.max_depth_reached}
                {checkOutcome.cycle_detected ? " · Cycle Guard Triggered" : ""}
              </p>
              {checkOutcome.witness_path.length > 0 && (
                <p className="mt-1 font-mono text-[11px] break-all">
                  Witness: {checkOutcome.witness_path.join(" -> ")}
                </p>
              )}
            </div>
          )}
        </form>
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-slate-800">
          Tenant Policies ({policies.length})
        </h3>
        {policies.length === 0 ? (
          <p className="text-xs text-slate-500">No ReBAC isolation policies registered yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
            {policies.map((policy) => (
              <li
                key={policy.policy_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs"
              >
                <div className="space-y-0.5">
                  <div className="font-semibold text-slate-900">
                    {policy.spec.policy_name}{" "}
                    <span className="font-mono font-normal text-slate-500">
                      ({policy.policy_id})
                    </span>
                  </div>
                  <div className="text-slate-600">
                    Status: <span className="font-medium">{policy.status}</span> · v{policy.version}{" "}
                    · Tuples: {policy.tuple_count}
                    {policy.degraded_fallback_used ? " · Degraded Fail-Closed" : ""}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setSelectedPolicyId(policy.policy_id)}
                    className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    Select
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeletePolicy(policy.policy_id)}
                    className="rounded border border-rose-200 px-2.5 py-1 text-rose-700 hover:bg-rose-50"
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
