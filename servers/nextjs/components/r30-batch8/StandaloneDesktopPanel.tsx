"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface StandaloneDesktopPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type PlatformOS = "macos" | "windows" | "linux";

interface WatcherEventItem {
  id: string;
  file_hash_sha256: string;
  event_kind: "created" | "modified" | "deleted" | "renamed";
  reconciled: boolean;
  created_at: string;
}

interface DesktopDeviceItem {
  id: string;
  device_id: string;
  platform_os: PlatformOS;
  app_version: string;
  status: string;
  version: number;
  airgapped_mode: boolean;
  delta_cursor: number;
  keychain_bound: boolean;
  degraded_fallback_used: boolean;
  watcher_events: WatcherEventItem[];
}

interface ListDevicesResponse {
  items?: DesktopDeviceItem[];
}

export function StandaloneDesktopPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: StandaloneDesktopPanelProps) {
  const [platformOs, setPlatformOs] = useState<PlatformOS>("macos");
  const [appVersion, setAppVersion] = useState("1.4.0");
  const [airgappedMode, setAirgappedMode] = useState(false);
  const [items, setItems] = useState<DesktopDeviceItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/standalone-desktop-application`;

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

  const loadDevices = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as ListDevicesResponse;
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load desktop devices");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const idem = `r30-f39-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          platform_os: platformOs,
          app_version: appVersion,
          airgapped_mode: airgappedMode,
          delta_cursor: 0,
          keychain_bound: true,
        }),
      });
      if (!res.ok) throw new Error(`Register failed: HTTP ${res.status}`);
      await loadDevices();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Register failed");
    } finally {
      setLoading(false);
    }
  };

  const handleSyncDelta = async (item: DesktopDeviceItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}/sync-delta`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({
        expected_version: item.version,
        remote_cursor: item.delta_cursor,
        events: [],
      }),
    });
    if (!res.ok) {
      setError(`Sync delta failed: HTTP ${res.status}`);
      return;
    }
    await loadDevices();
  };

  const handleTogglePause = async (item: DesktopDeviceItem) => {
    setError(null);
    const nextStatus = item.status === "PAUSED" ? "SYNCED" : "PAUSED";
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: nextStatus }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    await loadDevices();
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
    await loadDevices();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F39 — Standalone Desktop Application
          </h2>
          <p className="text-xs text-slate-500">
            Native shell sync backend (contracts.desktop.shell.v1) for macOS, Windows, and Linux with SHA-256 watched-folder deduplication and delta reconciliation.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadDevices()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={(e) => void handleCreate(e)} className="mt-4 flex flex-wrap items-center gap-3">
        <select
          aria-label="Platform OS"
          value={platformOs}
          onChange={(e) => setPlatformOs(e.target.value as PlatformOS)}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          <option value="macos">macOS</option>
          <option value="windows">Windows</option>
          <option value="linux">Linux</option>
        </select>
        <input
          aria-label="App version"
          value={appVersion}
          onChange={(e) => setAppVersion(e.target.value)}
          className="w-32 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          placeholder="1.4.0"
        />
        <label className="flex items-center gap-1.5 text-xs text-slate-700">
          <input
            type="checkbox"
            checked={airgappedMode}
            onChange={(e) => setAirgappedMode(e.target.checked)}
          />
          Airgapped mode
        </label>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Saving..." : "Register Device"}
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
                {item.platform_os} · v{item.app_version}
              </span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.status} · rev {item.version} · cursor {item.delta_cursor}
                {item.airgapped_mode ? " · airgapped" : ""}
                {item.degraded_fallback_used ? " · degraded" : ""}
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleSyncDelta(item)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Sync Delta
              </button>
              <button
                type="button"
                onClick={() => void handleTogglePause(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                {item.status === "PAUSED" ? "Resume" : "Pause"}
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
