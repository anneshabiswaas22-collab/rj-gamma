"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface FederationMarketplacePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type Capability = "decks:read" | "templates:import" | "themes:share" | "datasets:query";

interface FederationListingItem {
  id: string;
  link_id: string;
  asset_slug: string;
  license_tier: "community" | "team" | "enterprise";
  active: boolean;
  created_at: string;
}

interface FederationLinkItem {
  id: string;
  link_id: string;
  partner_org_id: string;
  status: "ACTIVE" | "NEGOTIATING" | "SUSPENDED" | "REVOKED";
  version: number;
  shared_capabilities: Capability[];
  handshake_ms: number;
  handshake_sla_ok: boolean;
  degraded_fallback_used: boolean;
  listings: FederationListingItem[];
}

const ALL_CAPABILITIES: readonly Capability[] = [
  "decks:read",
  "templates:import",
  "themes:share",
  "datasets:query",
];

export function FederationMarketplacePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: FederationMarketplacePanelProps) {
  const [partnerOrgId, setPartnerOrgId] = useState("org-acme-partner");
  const [selectedCaps, setSelectedCaps] = useState<Capability[]>([
    "decks:read",
    "templates:import",
  ]);
  const [assetSlug, setAssetSlug] = useState("q4-executive-template-pack");
  const [items, setItems] = useState<FederationLinkItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/cross-org-federated-sharing-data-marketplace`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const h: Record<string, string> = {};
      if (includeJson) h["Content-Type"] = "application/json";
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadLinks = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: FederationLinkItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load federation links");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadLinks();
  }, [loadLinks]);

  const toggleCapability = (cap: Capability) => {
    setSelectedCaps((prev) =>
      prev.includes(cap) ? prev.filter((c) => c !== cap) : [...prev, cap]
    );
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedCaps.length === 0) {
      setError("Select at least one capability to federate.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const idem = `r30-f37-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          partner_org_id: partnerOrgId.trim(),
          requested_capabilities: selectedCaps,
          listings: assetSlug.trim()
            ? [{ asset_slug: assetSlug.trim(), license_tier: "team", active: true }]
            : [],
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      await loadLinks();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleNegotiate = async (item: FederationLinkItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}/negotiate`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({
        partner_capabilities: selectedCaps.length > 0 ? selectedCaps : ["decks:read"],
      }),
    });
    if (!res.ok) {
      setError(`Negotiate failed: HTTP ${res.status}`);
      return;
    }
    await loadLinks();
  };

  const handleToggleSuspend = async (item: FederationLinkItem) => {
    setError(null);
    const nextStatus = item.status === "SUSPENDED" ? "ACTIVE" : "SUSPENDED";
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: nextStatus }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    await loadLinks();
  };

  const handleDelete = async (id: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${id}`, {
      method: "DELETE",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Delete failed: HTTP ${res.status}`);
      return;
    }
    await loadLinks();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F37 — Cross-Org Federated Sharing &amp; Data Marketplace
          </h2>
          <p className="text-xs text-slate-500">
            Feature-negotiated capability handshakes with SHA-256 token digests and sub-50ms SLA checks.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadLinks()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="flex flex-wrap gap-3">
          <input
            aria-label="Partner organization ID"
            value={partnerOrgId}
            onChange={(e) => setPartnerOrgId(e.target.value)}
            placeholder="partner-org-id"
            className="min-w-[200px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
          <input
            aria-label="Marketplace asset slug"
            value={assetSlug}
            onChange={(e) => setAssetSlug(e.target.value)}
            placeholder="asset-slug (optional)"
            className="min-w-[200px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Linking..." : "Create Federation Link"}
          </button>
        </div>

        <div className="flex flex-wrap gap-3 text-xs text-slate-700">
          {ALL_CAPABILITIES.map((cap) => (
            <label key={cap} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={selectedCaps.includes(cap)}
                onChange={() => toggleCapability(cap)}
              />
              <span>{cap}</span>
            </label>
          ))}
        </div>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
            <div className="space-y-1">
              <div>
                <span className="font-semibold text-slate-900">{item.partner_org_id}</span>{" "}
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                  {item.status} · v{item.version} · {item.handshake_ms.toFixed(2)}ms
                  {item.handshake_sla_ok ? " (SLA OK)" : " (SLA WARN)"}
                </span>
              </div>
              <div className="text-slate-500">
                Caps: {item.shared_capabilities.join(", ")} · Listings: {item.listings.length}
              </div>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleNegotiate(item)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Negotiate
              </button>
              <button
                type="button"
                onClick={() => void handleToggleSuspend(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                {item.status === "SUSPENDED" ? "Activate" : "Suspend"}
              </button>
              <button
                type="button"
                onClick={() => void handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
