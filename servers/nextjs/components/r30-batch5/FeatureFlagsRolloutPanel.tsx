"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface FeatureFlagsRolloutPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface FlagResult {
  flag_id: string;
  flag_key: string;
  status: string;
  version: number;
  rollout_percentage: number;
  kill_switch: boolean;
}

interface EvalResponse {
  subject_key: string;
  enabled: boolean;
  bucket_value: number;
  reason: string;
  eval_ms: number;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/r16-feature-flags-controlled-rollout-sdk";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): FlagResult[] {
  if (Array.isArray(payload)) return payload as FlagResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as FlagResult[];
    if (Array.isArray(obj.data)) return obj.data as FlagResult[];
    if (Array.isArray(obj.results)) return obj.results as FlagResult[];
  }
  return [];
}

export function FeatureFlagsRolloutPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: FeatureFlagsRolloutPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [flagKey, setFlagKey] = useState("ai.deck_v2_streaming");
  const [rolloutPct, setRolloutPct] = useState("25");
  const [subjectKey, setSubjectKey] = useState("user:alpha-01");
  const [flags, setFlags] = useState<FlagResult[]>([]);
  const [flag, setFlag] = useState<FlagResult | null>(null);
  const [evalResult, setEvalResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) headers["Idempotency-Key"] = `f25-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      return headers;
    },
    [authToken, apiKey]
  );

  const loadFlags = useCallback(async () => {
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
      setFlags(list);
      if (list.length > 0) {
        setFlag((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadFlags();
    }
  }, [authToken, apiKey, loadFlags]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setEvalResult(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({ flag_key: flagKey, rollout_percentage: Number(rolloutPct) || 0 }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as FlagResult;
        setFlag(created);
        setFlags((prev) => [created, ...prev.filter((item) => item.flag_id !== created.flag_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleEvaluate = async () => {
    if (!flag) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${flag.flag_id}/evaluate`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ subject_key: subjectKey }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const result = body as EvalResponse;
        setEvalResult(`${result.subject_key} => ${result.enabled ? "ENABLED" : "DISABLED"} (bucket ${result.bucket_value}, ${result.reason}, ${result.eval_ms}ms)`);
      } else {
        setError(getErrorMessage(body, `Eval failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleToggleKillSwitch = async () => {
    if (!flag) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${flag.flag_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: flag.version, kill_switch: !flag.kill_switch }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as FlagResult;
        setFlag(updated);
        setFlags((prev) => prev.map((item) => (item.flag_id === updated.flag_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Toggle failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!flag) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${flag.flag_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = flag.flag_id;
        setFlags((prev) => prev.filter((item) => item.flag_id !== deletedId));
        setFlag(null);
        setEvalResult(null);
        await loadFlags();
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
    <section aria-labelledby="r30-f25-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f25-heading" className="text-lg font-semibold text-slate-900">
        R30-F25: R16 Feature Flags &amp; Controlled Rollout SDK
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic SHA-256 percentage bucketing, allow/deny targeting, instant kill-switch, and sub-5ms evaluation SLA.
      </p>
      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f25-flag-key" className="block text-xs font-medium text-slate-700">Flag Key</label>
            <input id="f25-flag-key" value={flagKey} onChange={(e) => setFlagKey(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f25-rollout" className="block text-xs font-medium text-slate-700">Rollout %</label>
            <input id="f25-rollout" type="number" min={0} max={100} value={rolloutPct} onChange={(e) => setRolloutPct(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
          <div>
            <label htmlFor="f25-subject" className="block text-xs font-medium text-slate-700">Eval Subject Key</label>
            <input id="f25-subject" value={subjectKey} onChange={(e) => setSubjectKey(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Saving..." : "Create Rollout Flag"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadFlags()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({flags.length})
            </button>
          )}
          {flag && (
            <>
              <button type="button" onClick={handleEvaluate} disabled={loading} className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700">
                Evaluate Subject
              </button>
              <button type="button" onClick={handleToggleKillSwitch} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                {flag.kill_switch ? "Disable Kill-Switch" : "Engage Kill-Switch"} (v{flag.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Delete Flag
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {flags.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {flags.map((item) => (
            <button
              key={item.flag_id}
              type="button"
              onClick={() => {
                setFlag(item);
                setEvalResult(null);
              }}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                flag?.flag_id === item.flag_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.flag_key} ({item.rollout_percentage}%)
            </button>
          ))}
        </div>
      )}
      {flag && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">{flag.flag_key} — {flag.rollout_percentage}% ({flag.kill_switch ? "KILL-SWITCH ON" : flag.status})</div>
          {evalResult && <div className="mt-1 font-mono text-xs text-emerald-700">{evalResult}</div>}
        </div>
      )}
    </section>
  );
}

export default FeatureFlagsRolloutPanel;
