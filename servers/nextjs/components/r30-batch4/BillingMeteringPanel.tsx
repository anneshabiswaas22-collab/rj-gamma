"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface BillingMeteringPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface BillingEntitlementResult {
  entitlement_id: string;
  plan_tier: string;
  status: string;
  version: number;
  monthly_quota: number;
  used_units: number;
  remaining_units: number;
  utilization_pct: number;
  entitlement_check_ms: number;
  entitlement_sla_ok: boolean;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/stripe-usage-metering-self-serve-billing";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): BillingEntitlementResult[] {
  if (Array.isArray(payload)) return payload as BillingEntitlementResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as BillingEntitlementResult[];
    if (Array.isArray(obj.data)) return obj.data as BillingEntitlementResult[];
    if (Array.isArray(obj.results)) return obj.results as BillingEntitlementResult[];
  }
  return [];
}

export function BillingMeteringPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: BillingMeteringPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [planTier, setPlanTier] = useState("starter");
  const [meterName, setMeterName] = useState("deck_generations");
  const [quantity, setQuantity] = useState("100");
  const [entitlements, setEntitlements] = useState<BillingEntitlementResult[]>([]);
  const [entitlement, setEntitlement] = useState<BillingEntitlementResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f20-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadEntitlements = useCallback(async () => {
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
      setEntitlements(list);
      if (list.length > 0) {
        setEntitlement((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadEntitlements();
    }
  }, [authToken, apiKey, loadEntitlements]);

  const handleProvision = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({ plan_tier: planTier, hard_cap_enabled: true }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Provision failed (${res.status})`));
      } else {
        const created = body as BillingEntitlementResult;
        setEntitlement(created);
        setEntitlements((prev) => [created, ...prev.filter((item) => item.entitlement_id !== created.entitlement_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleRecordUsage = async () => {
    if (!entitlement) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${entitlement.entitlement_id}/record-usage`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          meter_name: meterName,
          quantity: Number(quantity) || 1,
          idempotency_event_id: `evt-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok && body && typeof body === "object" && "entitlement" in body) {
        const updated = (body as { entitlement: BillingEntitlementResult }).entitlement;
        setEntitlement(updated);
        setEntitlements((prev) => prev.map((item) => (item.entitlement_id === updated.entitlement_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Usage record failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleUpgrade = async () => {
    if (!entitlement) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${entitlement.entitlement_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: entitlement.version, plan_tier: "pro" }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as BillingEntitlementResult;
        setEntitlement(updated);
        setEntitlements((prev) => prev.map((item) => (item.entitlement_id === updated.entitlement_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Upgrade failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!entitlement) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${entitlement.entitlement_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = entitlement.entitlement_id;
        setEntitlements((prev) => prev.filter((item) => item.entitlement_id !== deletedId));
        setEntitlement(null);
        await loadEntitlements();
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
    <section aria-labelledby="r30-f20-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f20-heading" className="text-lg font-semibold text-slate-900">
        R30-F20: Stripe/Usage Metering &amp; Self-Serve Billing
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Windowed usage aggregation, immutable ledger auditing, tiered plan quota caps, and sub-10ms entitlement checks.
      </p>
      <form onSubmit={handleProvision} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f20-plan-tier" className="block text-xs font-medium text-slate-700">Plan Tier</label>
            <select id="f20-plan-tier" value={planTier} onChange={(e) => setPlanTier(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm">
              <option value="free">Free (1,000)</option>
              <option value="starter">Starter (25,000)</option>
              <option value="pro">Pro (250,000)</option>
              <option value="enterprise">Enterprise (2,000,000)</option>
            </select>
          </div>
          <div>
            <label htmlFor="f20-meter-name" className="block text-xs font-medium text-slate-700">Meter Name</label>
            <input id="f20-meter-name" value={meterName} onChange={(e) => setMeterName(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
          <div>
            <label htmlFor="f20-quantity" className="block text-xs font-medium text-slate-700">Usage Quantity</label>
            <input id="f20-quantity" type="number" min={1} value={quantity} onChange={(e) => setQuantity(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Working..." : "Provision Entitlement"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadEntitlements()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({entitlements.length})
            </button>
          )}
          {entitlement && (
            <>
              <button type="button" onClick={handleRecordUsage} disabled={loading} className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700">
                Record Usage
              </button>
              <button type="button" onClick={handleUpgrade} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Upgrade to Pro (v{entitlement.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Archive Entitlement
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {entitlements.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {entitlements.map((item) => (
            <button
              key={item.entitlement_id}
              type="button"
              onClick={() => setEntitlement(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                entitlement?.entitlement_id === item.entitlement_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.plan_tier} ({item.status})
            </button>
          ))}
        </div>
      )}
      {entitlement && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            Tier: {entitlement.plan_tier} — <span className="font-mono">{entitlement.status}</span>
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Used: {entitlement.used_units} / {entitlement.monthly_quota} ({entitlement.utilization_pct}%) | Check: {entitlement.entitlement_check_ms}ms ({entitlement.entitlement_sla_ok ? "SLA OK" : "SLA BREACH"})
          </div>
        </div>
      )}
    </section>
  );
}

export default BillingMeteringPanel;
