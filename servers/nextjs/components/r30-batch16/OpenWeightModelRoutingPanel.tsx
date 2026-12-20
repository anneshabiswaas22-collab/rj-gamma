"use client";

import React, { useCallback, useState } from "react";

export interface OpenWeightModelRoutingPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface OpenWeightRouteRecord {
  id: string;
  route_name: string;
  model_id: string;
  license_spdx: string;
  endpoint_url: string;
  max_vram_gb: number;
  cost_per_1m_tokens_usd: number;
  commercial_safe: boolean;
  routing_score: number;
  status: "active" | "quarantined";
  version: number;
}

const SPDX_OPTIONS = [
  "Apache-2.0",
  "MIT",
  "BSD-3-Clause",
  "Llama-3-Community-Commercial",
] as const;

export function OpenWeightModelRoutingPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: OpenWeightModelRoutingPanelProps) {
  const [items, setItems] = useState<OpenWeightRouteRecord[]>([]);
  const [routeName, setRouteName] = useState("Primary Qwen Coder Route");
  const [modelId, setModelId] = useState("Qwen/Qwen2.5-Coder-32B-Instruct");
  const [licenseSpdx, setLicenseSpdx] = useState<string>("Apache-2.0");
  const [endpointUrl, setEndpointUrl] = useState("https://inference.example.com/v1/chat/completions");
  const [maxVramGb, setMaxVramGb] = useState(64);
  const [costPer1m, setCostPer1m] = useState(0.45);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f79/open-weight-model-routing`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} commercial-safe model route(s).`);
    } catch (err) {
      setStatusMsg(`Load failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [endpoint, buildHeaders]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { ...buildHeaders(), "Idempotency-Key": `f79-ui-${Date.now()}` },
        body: JSON.stringify({
          route_name: routeName,
          model_id: modelId,
          license_spdx: licenseSpdx,
          endpoint_url: endpointUrl,
          max_vram_gb: Number(maxVramGb),
          cost_per_1m_tokens_usd: Number(costPer1m),
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Registered ${created.route_name} (${created.license_spdx}, score ${created.routing_score}).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Register failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleToggleStatus = async (item: OpenWeightRouteRecord) => {
    setLoading(true);
    const nextStatus = item.status === "active" ? "quarantined" : "active";
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          status: nextStatus,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Updated ${item.route_name} to ${nextStatus}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Update failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted route ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f79-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f79-heading" className="text-lg font-semibold">
            R30-F79: Open-Weight AI Model Research &amp; Commercial-Safe Routing
          </h2>
          <p className="text-xs text-gray-600">
            Register SSRF-validated, SPDX commercial-safe open-weight model endpoints with signed policy digests and routing scores.
          </p>
        </div>
        <button
          type="button"
          onClick={loadItems}
          disabled={loading}
          className="rounded border px-3 py-1 text-xs font-medium hover:bg-gray-100"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <label className="text-xs font-medium">
          Route Name
          <input
            value={routeName}
            onChange={(e) => setRouteName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Model ID
          <input
            value={modelId}
            onChange={(e) => setModelId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          SPDX License
          <select
            value={licenseSpdx}
            onChange={(e) => setLicenseSpdx(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            {SPDX_OPTIONS.map((spdx) => (
              <option key={spdx} value={spdx}>
                {spdx}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs font-medium md:col-span-2">
          HTTPS Endpoint URL
          <input
            type="url"
            value={endpointUrl}
            onChange={(e) => setEndpointUrl(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-xs font-medium">
            Max VRAM (GB)
            <input
              type="number"
              min={1}
              max={2048}
              value={maxVramGb}
              onChange={(e) => setMaxVramGb(Number(e.target.value))}
              required
              className="mt-1 w-full rounded border px-2 py-1 text-sm"
            />
          </label>
          <label className="text-xs font-medium">
            $/1M Tokens
            <input
              type="number"
              min={0}
              step="0.01"
              value={costPer1m}
              onChange={(e) => setCostPer1m(Number(e.target.value))}
              required
              className="mt-1 w-full rounded border px-2 py-1 text-sm"
            />
          </label>
        </div>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Register Commercial-Safe Route
          </button>
        </div>
      </form>

      {statusMsg && (
        <p role="status" className="mt-2 text-xs text-gray-700">
          {statusMsg}
        </p>
      )}

      <ul className="mt-3 space-y-2">
        {items.map((item) => (
          <li key={item.id} className="flex items-center justify-between gap-2 rounded border p-2 text-xs">
            <div>
              <span className="font-semibold">{item.route_name}</span> ({item.model_id}) [{item.license_spdx}] —{" "}
              score {item.routing_score}, {item.max_vram_gb}GB VRAM, ${item.cost_per_1m_tokens_usd}/1M ({item.status})
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => handleToggleStatus(item)}
                disabled={loading}
                className="rounded border px-2 py-0.5 hover:bg-gray-100"
              >
                {item.status === "active" ? "Quarantine" : "Activate"}
              </button>
              <button
                type="button"
                onClick={() => handleDelete(item.id)}
                disabled={loading}
                className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
