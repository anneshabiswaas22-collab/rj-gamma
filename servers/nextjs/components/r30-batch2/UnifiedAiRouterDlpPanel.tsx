"use client";

import React, { useCallback, useState } from "react";

export interface UnifiedAiRouterDlpPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface RoutingTraceResult {
  resource_id: string;
  status: string;
  version: number;
  selected_model: string;
  dlp_findings_count: number;
  audit_checksum: string;
  routing: {
    provider: string;
    p95_latency_ms: number;
    cost_per_1k_usd: number;
    router_overhead_ms: number;
    pareto_frontier: string[];
    degraded_fallback: boolean;
  };
  dlp: {
    action: string;
    findings_count: number;
    categories: string[];
    sanitized_prompt_preview: string;
  };
}

interface UsageLedgerSummary {
  total_routed_requests: number;
  total_prompt_tokens: number;
  total_estimated_cost_usd: number;
  max_router_overhead_ms: number;
}

export function UnifiedAiRouterDlpPanel({
  apiBaseUrl = "/api/v2/rj_gamma/r38-unified-ai-router-dlp-guardrails",
  authToken,
  apiKey,
}: UnifiedAiRouterDlpPanelProps) {
  const [prompt, setPrompt] = useState(
    "Summarize Q4 ARR deck for finance@example.com without leaking secrets."
  );
  const [taskProfile, setTaskProfile] = useState<
    "balanced" | "low_cost" | "low_latency" | "max_quality"
  >("balanced");
  const [dlpAction, setDlpAction] = useState<"redact" | "block" | "audit_only">("redact");
  const [residency, setResidency] = useState<"us" | "eu" | "apac">("us");
  const [trace, setTrace] = useState<RoutingTraceResult | null>(null);
  const [usage, setUsage] = useState<UsageLedgerSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f10-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const refreshUsage = useCallback(async () => {
    const res = await fetch(`${apiBaseUrl}/usage`, {
      method: "GET",
      credentials: "include",
      headers: buildHeaders(false),
    });
    if (res.ok) setUsage((await res.json()) as UsageLedgerSummary);
  }, [apiBaseUrl, buildHeaders]);

  const handleRoute = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({ prompt, task_profile: taskProfile, dlp_action: dlpAction, data_residency: residency }),
      });
      const body = await res.json();
      if (!res.ok) setError(body.message || `Routing failed (${res.status})`);
      else {
        setTrace(body as RoutingTraceResult);
        await refreshUsage();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleEscalate = async () => {
    if (!trace) return;
    setLoading(true);
    try {
      const res = await fetch(`${apiBaseUrl}/${trace.resource_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: trace.version, status: "ESCALATED" }),
      });
      const body = await res.json();
      if (res.ok) setTrace(body as RoutingTraceResult);
      else setError(body.message || `Update failed (${res.status})`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!trace) return;
    setLoading(true);
    try {
      const res = await fetch(`${apiBaseUrl}/${trace.resource_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setTrace(null);
        await refreshUsage();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!authToken && !apiKey) return;
    const headers: Record<string, string> = {};
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    void fetch(`${baseUrl}/api/v2/rj_gamma/r38-unified-ai-router-dlp-guardrails`, { headers }).catch(() => undefined);
  }, [authToken, apiKey, baseUrl]);

  return (
    <section aria-labelledby="r30-f10-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 id="r30-f10-heading" className="text-lg font-semibold text-slate-900">
            R30-F10: Unified AI Router &amp; DLP Guardrails
          </h2>
          <p className="text-sm text-slate-600">
            Pareto cost-latency-quality routing with HMAC PII redaction and immutable usage ledger.
          </p>
        </div>
        <button type="button" onClick={refreshUsage} className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
          Refresh Ledger
        </button>
      </div>
      <form onSubmit={handleRoute} className="space-y-4">
        <div>
          <label htmlFor="f10-prompt" className="block text-sm font-medium text-slate-700">Prompt Payload</label>
          <textarea id="f10-prompt" rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900" required />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f10-profile" className="block text-xs font-medium text-slate-700">Pareto Profile</label>
            <select id="f10-profile" value={taskProfile} onChange={(e) => setTaskProfile(e.target.value as "balanced" | "low_cost" | "low_latency" | "max_quality")} className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm">
              <option value="balanced">Balanced</option>
              <option value="low_cost">Low Cost</option>
              <option value="low_latency">Low Latency</option>
              <option value="max_quality">Max Quality</option>
            </select>
          </div>
          <div>
            <label htmlFor="f10-dlp" className="block text-xs font-medium text-slate-700">DLP Action</label>
            <select id="f10-dlp" value={dlpAction} onChange={(e) => setDlpAction(e.target.value as "redact" | "block" | "audit_only")} className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm">
              <option value="redact">Redact (HMAC)</option>
              <option value="block">Block (422)</option>
              <option value="audit_only">Audit Only</option>
            </select>
          </div>
          <div>
            <label htmlFor="f10-residency" className="block text-xs font-medium text-slate-700">Data Residency</label>
            <select id="f10-residency" value={residency} onChange={(e) => setResidency(e.target.value as "us" | "eu" | "apac")} className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm">
              <option value="us">US</option>
              <option value="eu">EU</option>
              <option value="apac">APAC</option>
            </select>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Routing..." : "Route & Scan DLP"}
          </button>
          {trace && (
            <>
              <button type="button" onClick={handleEscalate} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700 hover:bg-amber-50">
                Escalate Trace (v{trace.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50">
                Delete Trace (Keep Ledger)
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {trace && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">Selected Model: <span className="font-mono">{trace.selected_model}</span> ({trace.status})</div>
          <div className="mt-1 text-xs text-slate-600">
            Overhead: {trace.routing.router_overhead_ms}ms | DLP Findings: {trace.dlp_findings_count} | Frontier: {trace.routing.pareto_frontier.join(", ")}
          </div>
          <p className="mt-2 rounded bg-white p-2 font-mono text-xs text-slate-800">{trace.dlp.sanitized_prompt_preview}</p>
        </div>
      )}
      {usage && (
        <div className="mt-3 text-xs text-slate-600">
          Immutable Ledger: {usage.total_routed_requests} requests | {usage.total_prompt_tokens} tokens | ${usage.total_estimated_cost_usd.toFixed(6)} USD
        </div>
      )}
    </section>
  );
}

export default UnifiedAiRouterDlpPanel;
