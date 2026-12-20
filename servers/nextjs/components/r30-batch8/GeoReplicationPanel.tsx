"use client";

import React, { useCallback, useEffect, useState } from "react";

type RegionCode = "us-east-1" | "eu-central-1" | "ap-south-1" | "ap-northeast-1";
type RoutingMode = "active_active" | "active_passive" | "geo_pinned";

export interface GeoReplicationPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface LagEventItem {
  id: string;
  target_region: string;
  lag_ms: number;
  healthy: boolean;
  created_at: string;
}

interface GeoShardItem {
  id: string;
  shard_id: string;
  home_region: RegionCode;
  replica_regions: RegionCode[];
  routing_mode: RoutingMode;
  geo_dns_endpoint: string;
  status: string;
  version: number;
  ttfb_ms: number;
  ttfb_sla_ok: boolean;
  lag_events: LagEventItem[];
}

const ALL_REGIONS: RegionCode[] = [
  "us-east-1",
  "eu-central-1",
  "ap-south-1",
  "ap-northeast-1",
];

export function GeoReplicationPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: GeoReplicationPanelProps) {
  const [homeRegion, setHomeRegion] = useState<RegionCode>("us-east-1");
  const [routingMode, setRoutingMode] = useState<RoutingMode>("active_active");
  const [items, setItems] = useState<GeoShardItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/active-active-multi-region-geo-replication`;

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

  const loadShards = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: GeoShardItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load geo-replication shards");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadShards();
  }, [loadShards]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const replicas = ALL_REGIONS.filter((r) => r !== homeRegion).slice(0, 2);
      const idem = `r30-f36-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          home_region: homeRegion,
          replica_regions: replicas,
          routing_mode: routingMode,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      await loadShards();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleFailover = async (item: GeoShardItem) => {
    setError(null);
    const targetRegion = item.replica_regions[0];
    const res = await fetch(`${endpoint}/${item.id}/failover`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify(
        targetRegion
          ? { target_region: targetRegion, reason: "manual_console_failover" }
          : { reason: "manual_console_failover" }
      ),
    });
    if (!res.ok) {
      setError(`Failover failed: HTTP ${res.status}`);
      return;
    }
    await loadShards();
  };

  const handleDrain = async (item: GeoShardItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: "DRAINING" }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    await loadShards();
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
    await loadShards();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F36 — Active-Active Multi-Region Geo-Replication
          </h2>
          <p className="text-xs text-slate-500">
            Geo-DNS tenant home-region routing with active-active failover promotion and sub-80ms P95 edge-to-region TTFB.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadShards()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap gap-3">
        <select
          aria-label="Home region"
          value={homeRegion}
          onChange={(e) => setHomeRegion(e.target.value as RegionCode)}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          {ALL_REGIONS.map((region) => (
            <option key={region} value={region}>
              {region}
            </option>
          ))}
        </select>
        <select
          aria-label="Routing mode"
          value={routingMode}
          onChange={(e) => setRoutingMode(e.target.value as RoutingMode)}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          <option value="active_active">Active-Active</option>
          <option value="active_passive">Active-Passive</option>
          <option value="geo_pinned">Geo-Pinned</option>
        </select>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Provisioning..." : "Provision Geo Shard"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
            <div>
              <span className="font-semibold text-slate-900">
                {item.home_region} → [{item.replica_regions.join(", ")}]
              </span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.routing_mode} · {item.status} · v{item.version} · {item.ttfb_ms.toFixed(1)}ms TTFB{" "}
                {item.ttfb_sla_ok ? "(SLA OK)" : "(SLA BREACH)"}
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleFailover(item)}
                className="rounded border border-amber-300 px-2 py-1 text-amber-700 hover:bg-amber-50"
              >
                Failover
              </button>
              <button
                type="button"
                onClick={() => void handleDrain(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Drain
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
