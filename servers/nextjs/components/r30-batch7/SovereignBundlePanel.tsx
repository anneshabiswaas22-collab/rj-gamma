"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface SovereignBundlePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface DriftEventItem {
  id: string;
  release_id: string;
  component: string;
  expected_digest: string;
  observed_digest: string;
  reconciled: boolean;
  created_at: string;
}

interface SovereignReleaseItem {
  id: string;
  release_id: string;
  release_tag: string;
  chart_version: string;
  airgapped_mode: boolean;
  image_digest_sha256: string;
  status: string;
  version: number;
  cold_boot_estimate_seconds: number;
  sla_ok: boolean;
  drift_events?: DriftEventItem[];
}

export function SovereignBundlePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: SovereignBundlePanelProps) {
  const [releaseTag, setReleaseTag] = useState("v1.0.0-sovereign");
  const [chartVersion, setChartVersion] = useState("1.0.0");
  const [registryMirror, setRegistryMirror] = useState("registry.sovereign.local/rj-gamma");
  const [airgappedMode, setAirgappedMode] = useState(true);
  const [replicas, setReplicas] = useState(2);
  const [items, setItems] = useState<SovereignReleaseItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/air-gapped-sovereign-docker-helm-bundle`;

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

  const loadReleases = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: SovereignReleaseItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load sovereign releases");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadReleases();
  }, [loadReleases]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const idem = `r30-f31-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          release_tag: releaseTag,
          chart_version: chartVersion,
          registry_mirror: registryMirror,
          airgapped_mode: airgappedMode,
          replicas,
          enable_tls: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setNotice("Sovereign release bundle generated.");
      await loadReleases();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleReconcile = async (item: SovereignReleaseItem) => {
    setError(null);
    setNotice(null);
    const res = await fetch(`${endpoint}/${item.id}/reconcile`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({ component: "api-server", force_reconcile: true }),
    });
    if (!res.ok) {
      setError(`Reconcile failed: HTTP ${res.status}`);
      return;
    }
    setNotice(`Drift reconciled for ${item.release_tag}.`);
    await loadReleases();
  };

  const handleArchive = async (item: SovereignReleaseItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: "ARCHIVED" }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    await loadReleases();
  };

  const handleDownloadHelmYaml = async (item: SovereignReleaseItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}/helm-values`, {
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Helm values download failed: HTTP ${res.status}`);
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${item.id}-values.yaml`;
    a.click();
    URL.revokeObjectURL(url);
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
    await loadReleases();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F31 — Air-Gapped Sovereign Docker/Helm Bundle
          </h2>
          <p className="text-xs text-slate-500">
            Declarative GitOps reconciliation with pinned SHA-256 digests, Helm values.yaml export, and &lt;90s cold-boot SLA validation.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadReleases()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <input
            aria-label="Release tag"
            value={releaseTag}
            onChange={(e) => setReleaseTag(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="Release tag (e.g. v1.0.0-sovereign)"
          />
          <input
            aria-label="Chart version"
            value={chartVersion}
            onChange={(e) => setChartVersion(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="Chart version (e.g. 1.0.0)"
          />
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <input
            aria-label="Registry mirror"
            value={registryMirror}
            onChange={(e) => setRegistryMirror(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm sm:col-span-2"
            placeholder="registry.sovereign.local/rj-gamma"
          />
          <input
            aria-label="Replicas"
            type="number"
            min={1}
            max={32}
            value={replicas}
            onChange={(e) => setReplicas(Number(e.target.value))}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={airgappedMode}
              onChange={(e) => setAirgappedMode(e.target.checked)}
            />
            Air-Gapped Mode (deny external egress)
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Generating..." : "Create Sovereign Bundle"}
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}
      {notice && <p className="mt-3 text-xs font-medium text-emerald-700">{notice}</p>}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
            <div>
              <span className="font-semibold text-slate-900">{item.release_tag}</span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                chart {item.chart_version} · {item.status} · v{item.version} · boot {item.cold_boot_estimate_seconds}s
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleReconcile(item)}
                className="rounded border border-emerald-300 px-2 py-1 text-emerald-700 hover:bg-emerald-50"
              >
                Reconcile
              </button>
              <button
                type="button"
                onClick={() => void handleDownloadHelmYaml(item)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Download Helm YAML
              </button>
              <button
                type="button"
                onClick={() => void handleArchive(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Archive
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
