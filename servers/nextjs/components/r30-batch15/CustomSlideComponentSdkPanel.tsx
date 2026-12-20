"use client";

import React, { useCallback, useState } from "react";

export interface CustomSlideComponentSdkPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface SlideComponentRecord {
  id: string;
  component_name: string;
  semver: string;
  sandbox_policy: string;
  tsx_source_sha256: string;
  status: string;
  version: number;
}

const DEFAULT_TSX =
  "export function MetricCalloutCard({ title, value }: { title: string; value: string }) { return <div className='rounded border p-3'><h3>{title}</h3><p>{value}</p></div>; }";

const DEFAULT_SCHEMA = JSON.stringify(
  {
    type: "object",
    properties: {
      title: { type: "string" },
      value: { type: "string" },
    },
  },
  null,
  2
);

export function CustomSlideComponentSdkPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: CustomSlideComponentSdkPanelProps) {
  const [items, setItems] = useState<SlideComponentRecord[]>([]);
  const [componentName, setComponentName] = useState("MetricCalloutCard");
  const [semver, setSemver] = useState("1.0.0");
  const [tsxSource, setTsxSource] = useState(DEFAULT_TSX);
  const [zodSchemaJson, setZodSchemaJson] = useState(DEFAULT_SCHEMA);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f73/slide-components`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} slide component(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f73-ui-${Date.now()}` },
        body: JSON.stringify({
          component_name: componentName,
          semver,
          sandbox_policy: "allow-scripts",
          tsx_source: tsxSource,
          zod_schema_json: zodSchemaJson,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(`Registered ${created.component_name}@${created.semver} (${created.sandbox_policy}).`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Register failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted component ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f73-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f73-heading" className="text-lg font-semibold">
            R30-F73: Custom React/Tailwind Slide-Component SDK
          </h2>
          <p className="text-xs text-gray-600">
            Register sandboxed TSX slide components with strict allow-scripts policy and JSON/Zod prop schemas.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="text-xs font-medium">
          Component Name
          <input
            value={componentName}
            onChange={(e) => setComponentName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Semver
          <input
            value={semver}
            onChange={(e) => setSemver(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium md:col-span-2">
          Sandboxed TSX Source
          <textarea
            value={tsxSource}
            onChange={(e) => setTsxSource(e.target.value)}
            rows={3}
            required
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
          />
        </label>
        <label className="text-xs font-medium md:col-span-2">
          JSON / Zod Prop Schema
          <textarea
            value={zodSchemaJson}
            onChange={(e) => setZodSchemaJson(e.target.value)}
            rows={4}
            required
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
          />
        </label>
        <div className="md:col-span-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Register Slide Component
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
          <li key={item.id} className="flex items-center justify-between rounded border p-2 text-xs">
            <div>
              <span className="font-semibold">
                {item.component_name}@{item.semver}
              </span>{" "}
              [{item.sandbox_policy}] — v{item.version} ({item.status})
            </div>
            <button
              type="button"
              onClick={() => handleDelete(item.id)}
              className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
