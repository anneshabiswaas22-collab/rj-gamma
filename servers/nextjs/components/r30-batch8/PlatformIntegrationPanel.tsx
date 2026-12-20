"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface PlatformIntegrationPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface IntegrationItem {
  id: string;
  platform_id: string;
  sdk_version: string;
  status: string;
  version: number;
  standalone_verified: boolean;
  participants: string[];
  handoffs: Array<{ id: string; source_repo: string; target_repo: string }>;
}

export function PlatformIntegrationPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: PlatformIntegrationPanelProps) {
  const [platformId, setPlatformId] = useState<"P1" | "P5" | "P6">("P5");
  const [items, setItems] = useState<IntegrationItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/final-platform-integration`;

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

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: IntegrationItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load platform integrations");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const idem = `r30-f40-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          platform_id: platformId,
          participants: ["R05", "R09", "R17", "R23", "R30", "R36"],
          standalone_mode: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleHandoff = async (id: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${id}/handoff`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({ source_repo: "R30", target_repo: "R05" }),
    });
    if (!res.ok) {
      setError(`Handoff failed: HTTP ${res.status}`);
      return;
    }
    await loadItems();
  };

  const handleStandalone = async (item: IntegrationItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: "STANDALONE_ONLY" }),
    });
    if (!res.ok) {
      setError(`Patch failed: HTTP ${res.status}`);
      return;
    }
    await loadItems();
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
    await loadItems();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F40 — Final Platform Integration (P5 Atelier Creative Studio)
          </h2>
          <p className="text-xs text-slate-500">
            Frozen SDK (`contracts.platform.sdk.p1_p8.v1`) and CloudEvents 1.0 bridge guaranteeing 100% standalone independence.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap gap-3">
        <select
          aria-label="Target platform"
          value={platformId}
          onChange={(e) => setPlatformId(e.target.value as "P1" | "P5" | "P6")}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          <option value="P5">P5 — Atelier Creative Studio</option>
          <option value="P1">P1 — Meridian Revenue OS</option>
          <option value="P6">P6 — StrataIQ Intelligence Cloud</option>
        </select>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Connecting..." : "Register Platform Link"}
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
              <span className="font-semibold text-slate-900">{item.platform_id}</span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.status} · v{item.version} · handoffs {item.handoffs.length}
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleHandoff(item.id)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Emit Handoff
              </button>
              <button
                type="button"
                onClick={() => void handleStandalone(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Standalone Mode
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
