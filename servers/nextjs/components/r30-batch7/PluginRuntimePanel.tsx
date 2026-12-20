"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface PluginRuntimePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ExtensionExecutionLog {
  id: string;
  extension_id: string;
  hook_event: string;
  allowed: boolean;
  cold_start_ms: number;
  payload_sha256: string;
  created_at: string;
}

interface InstalledExtension {
  id: string;
  extension_id: string;
  tenant_id: string;
  status: "ACTIVE" | "DISABLED" | "DEGRADED" | "QUARANTINED";
  version: number;
  plugin_slug: string;
  plugin_version: string;
  hook_event: string;
  capabilities: string[];
  manifest_sha256: string;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  cold_start_ms: number;
  cold_start_sla_ok: boolean;
  execution_logs: ExtensionExecutionLog[];
  created_at: string;
  updated_at: string;
}

interface ExtensionListResponse {
  schema_version: string;
  items: InstalledExtension[];
  total: number;
}

interface HookInvokeResponse {
  extension_id: string;
  hook_event: string;
  required_capability: string;
  allowed: boolean;
  cold_start_ms: number;
  cold_start_sla_ok: boolean;
  execution_log_id: string;
}

interface ApiErrorResponse {
  code?: string;
  message?: string;
}

const ALLOWED_CAPABILITY_OPTIONS = [
  "deck:read",
  "deck:write",
  "theme:read",
  "export:pdf",
  "analytics:read",
] as const;

const ENDPOINT_PATH = "/api/v2/rj_gamma/sandboxed-plugin-marketplace-hook-runtime";

export function PluginRuntimePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: PluginRuntimePanelProps) {
  const [extensions, setExtensions] = useState<InstalledExtension[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [pluginSlug, setPluginSlug] = useState<string>("deck-watermark");
  const [pluginVersion, setPluginVersion] = useState<string>("1.0.0");
  const [hookEvent, setHookEvent] = useState<string>("deck.exported");
  const [selectedCaps, setSelectedCaps] = useState<string[]>(["deck:read", "export:pdf"]);
  const [invokeCap, setInvokeCap] = useState<string>("deck:read");

  const buildHeaders = useCallback(
    (includeJson: boolean, idempotencyKey?: string): Record<string, string> => {
      const headers: Record<string, string> = {};
      if (includeJson) {
        headers["Content-Type"] = "application/json";
      }
      if (authToken) {
        headers["Authorization"] = `Bearer ${authToken}`;
      }
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }
      if (idempotencyKey) {
        headers["Idempotency-Key"] = idempotencyKey;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadExtensions = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}`, {
        method: "GET",
        headers: buildHeaders(false),
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorResponse;
        throw new Error(errBody.message ?? `Failed to load extensions (${res.status})`);
      }
      const data = (await res.json()) as ExtensionListResponse;
      setExtensions(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load extensions");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, buildHeaders]);

  useEffect(() => {
    void loadExtensions();
  }, [loadExtensions]);

  const toggleCapability = (cap: string): void => {
    setSelectedCaps((prev) =>
      prev.includes(cap) ? prev.filter((item) => item !== cap) : [...prev, cap]
    );
  };

  const handleInstall = async (event: React.FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const idemKey = `ui-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}`, {
        method: "POST",
        headers: buildHeaders(true, idemKey),
        body: JSON.stringify({
          plugin_slug: pluginSlug.trim(),
          plugin_version: pluginVersion.trim(),
          hook_event: hookEvent.trim(),
          capabilities: selectedCaps,
        }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorResponse;
        throw new Error(errBody.message ?? `Install failed (${res.status})`);
      }
      const created = (await res.json()) as InstalledExtension;
      setNotice(`Installed ${created.plugin_slug} (${created.extension_id})`);
      await loadExtensions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to install extension");
    }
  };

  const handleToggleStatus = async (ext: InstalledExtension): Promise<void> => {
    setError(null);
    setNotice(null);
    const nextStatus = ext.status === "ACTIVE" ? "DISABLED" : "ACTIVE";
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${ext.extension_id}`, {
        method: "PATCH",
        headers: buildHeaders(true),
        body: JSON.stringify({
          expected_version: ext.version,
          status: nextStatus,
        }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorResponse;
        throw new Error(errBody.message ?? `Update failed (${res.status})`);
      }
      setNotice(`Updated ${ext.plugin_slug} to ${nextStatus}`);
      await loadExtensions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update extension");
    }
  };

  const handleInvokeHook = async (ext: InstalledExtension): Promise<void> => {
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${ext.extension_id}/invoke`, {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({
          hook_event: ext.hook_event,
          required_capability: invokeCap,
          payload: { source: "plugin-runtime-panel", extension_id: ext.extension_id },
        }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorResponse;
        throw new Error(errBody.message ?? `Invoke failed (${res.status})`);
      }
      const result = (await res.json()) as HookInvokeResponse;
      setNotice(
        `Hook ${result.hook_event}: ${result.allowed ? "ALLOWED" : "DENIED"} (${result.cold_start_ms} ms)`
      );
      await loadExtensions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to invoke hook");
    }
  };

  const handleDelete = async (ext: InstalledExtension): Promise<void> => {
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${ext.extension_id}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorResponse;
        throw new Error(errBody.message ?? `Delete failed (${res.status})`);
      }
      setNotice(`Deleted ${ext.plugin_slug} (${ext.extension_id})`);
      await loadExtensions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete extension");
    }
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Sandboxed Plugin &amp; Marketplace Hook Runtime
          </h2>
          <p className="text-xs text-slate-500">
            Capability-allowlisted extensions with HMAC-SHA256 manifest verification.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadExtensions()}
          className="rounded border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          {loading ? "Loading..." : "Refresh"}
        </button>
      </div>

      {error ? (
        <div className="mb-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      ) : null}

      {notice ? (
        <div className="mb-3 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
          {notice}
        </div>
      ) : null}

      <form onSubmit={(e) => void handleInstall(e)} className="mb-4 grid gap-3 rounded border border-slate-100 bg-slate-50 p-3">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <input
            type="text"
            value={pluginSlug}
            onChange={(e) => setPluginSlug(e.target.value)}
            placeholder="Plugin slug"
            required
            className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900"
          />
          <input
            type="text"
            value={pluginVersion}
            onChange={(e) => setPluginVersion(e.target.value)}
            placeholder="Version"
            required
            className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900"
          />
          <input
            type="text"
            value={hookEvent}
            onChange={(e) => setHookEvent(e.target.value)}
            placeholder="Hook event"
            required
            className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900"
          />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {ALLOWED_CAPABILITY_OPTIONS.map((cap) => (
            <label key={cap} className="flex items-center gap-1 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={selectedCaps.includes(cap)}
                onChange={() => toggleCapability(cap)}
              />
              {cap}
            </label>
          ))}
        </div>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs text-slate-600">
            <span>Invoke capability:</span>
            <select
              value={invokeCap}
              onChange={(e) => setInvokeCap(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900"
            >
              {ALLOWED_CAPABILITY_OPTIONS.map((cap) => (
                <option key={cap} value={cap}>
                  {cap}
                </option>
              ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={selectedCaps.length === 0}
            className="rounded bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Install Extension
          </button>
        </div>
      </form>

      <div className="space-y-2">
        {extensions.length === 0 && !loading ? (
          <p className="text-xs text-slate-500">No extensions installed.</p>
        ) : null}
        {extensions.map((ext) => (
          <div
            key={ext.extension_id}
            className="flex flex-col gap-2 rounded border border-slate-200 p-3 sm:flex-row sm:items-center sm:justify-between"
          >
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium text-slate-900">
                  {ext.plugin_slug}@{ext.plugin_version}
                </span>
                <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                  {ext.status}
                </span>
                <span className="text-[11px] text-slate-500">v{ext.version}</span>
              </div>
              <p className="text-xs text-slate-500">
                Hook: {ext.hook_event} | Caps: {ext.capabilities.join(", ")}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void handleInvokeHook(ext)}
                className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-500"
              >
                Invoke Hook
              </button>
              <button
                type="button"
                onClick={() => void handleToggleStatus(ext)}
                className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {ext.status === "ACTIVE" ? "Disable" : "Enable"}
              </button>
              <button
                type="button"
                onClick={() => void handleDelete(ext)}
                className="rounded border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
