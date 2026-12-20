"use client";

import React, { useCallback, useEffect, useState } from "react";

interface AirgapAuditItem {
  id: string;
  probe_target: string;
  blocked_egress_count: number;
  compliance_status: string;
  evidence_sha256: string;
  audited_at: string;
}

interface SovereignDeploymentItem {
  id: string;
  deployment_name: string;
  runtime_engine: string;
  model_digest_sha256: string;
  storage_backend: string;
  airgap_egress_policy: string;
  helm_chart_version: string;
  manifest_yaml: string;
  attestation_hmac: string;
  attestation_valid: boolean;
  status: string;
  version: number;
  audits?: AirgapAuditItem[];
}

interface SovereignDeckStackPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/r30-f61/sovereign-deployments";
const DEFAULT_DIGEST = "0".repeat(64);

export function SovereignDeckStackPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: SovereignDeckStackPanelProps) {
  const [items, setItems] = useState<SovereignDeploymentItem[]>([]);
  const [selected, setSelected] = useState<SovereignDeploymentItem | null>(null);
  const [deploymentName, setDeploymentName] = useState("sovereign-deck-01");
  const [runtimeEngine, setRuntimeEngine] = useState("ollama");
  const [storageBackend, setStorageBackend] = useState("minio");
  const [egressPolicy, setEgressPolicy] = useState("zero_egress");
  const [modelDigest, setModelDigest] = useState(DEFAULT_DIGEST);
  const [helmVersion, setHelmVersion] = useState("1.0.0");
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const buildHeaders = useCallback(
    (extra: Record<string, string> = {}): HeadersInit => {
      const h: Record<string, string> = { "Content-Type": "application/json", ...extra };
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Load failed (${res.status})`);
      const data = await res.json();
      setItems(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load sovereign deployments");
    }
  }, [baseUrl, authToken, apiKey, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f61-${Date.now()}` }),
        body: JSON.stringify({
          deployment_name: deploymentName,
          runtime_engine: runtimeEngine,
          model_digest_sha256: modelDigest,
          storage_backend: storageBackend,
          airgap_egress_policy: egressPolicy,
          helm_chart_version: helmVersion,
          egress_endpoints: ["http://ollama.svc.cluster.local:11434"],
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created sovereign air-gapped deck stack deployment.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleInspect(itemId: string) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`Inspect failed (${res.status})`);
      const data = (await res.json()) as SovereignDeploymentItem;
      setSelected(data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Inspect failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(itemId: string) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) throw new Error(`Delete failed (${res.status})`);
      if (selected?.id === itemId) setSelected(null);
      setStatusMsg(`Deleted ${itemId}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-label="R30-F61 Sovereign Air-Gapped Self-Hosted Deck Stack"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F61 — Sovereign Air-Gapped Self-Hosted Deck Stack
          </h2>
          <p className="text-sm text-gray-600">
            Manage self-hosted runtime engines, zero-egress air-gap policies, and attested Helm manifests.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          className="rounded border px-3 py-1 text-sm"
        >
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <label className="text-sm">
          Deployment Name
          <input
            aria-label="Deployment Name"
            value={deploymentName}
            onChange={(e) => setDeploymentName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Runtime Engine
          <select
            aria-label="Runtime Engine"
            value={runtimeEngine}
            onChange={(e) => setRuntimeEngine(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="ollama">Ollama</option>
            <option value="vllm">vLLM</option>
            <option value="tgi">TGI</option>
          </select>
        </label>
        <label className="text-sm">
          Storage Backend
          <select
            aria-label="Storage Backend"
            value={storageBackend}
            onChange={(e) => setStorageBackend(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="minio">MinIO</option>
            <option value="ceph">Ceph</option>
            <option value="local_s3">Local S3</option>
          </select>
        </label>
        <label className="text-sm">
          Air-Gap Egress Policy
          <select
            aria-label="Air-Gap Egress Policy"
            value={egressPolicy}
            onChange={(e) => setEgressPolicy(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          >
            <option value="zero_egress">Zero Egress</option>
            <option value="allowlist_only">Allowlist Only</option>
          </select>
        </label>
        <label className="text-sm">
          Helm Chart Version
          <input
            aria-label="Helm Chart Version"
            value={helmVersion}
            onChange={(e) => setHelmVersion(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm md:col-span-3">
          Model Digest (SHA-256)
          <input
            aria-label="Model Digest SHA-256"
            value={modelDigest}
            onChange={(e) => setModelDigest(e.target.value)}
            minLength={64}
            maxLength={64}
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
            required
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Deploying..." : "Create Sovereign Deployment"}
          </button>
        </div>
      </form>

      {statusMsg && (
        <p role="status" className="text-sm text-green-700">
          {statusMsg}
        </p>
      )}
      {errorMsg && (
        <p role="alert" className="text-sm text-red-700">
          {errorMsg}
        </p>
      )}

      <ul className="divide-y rounded border" aria-label="Sovereign Deployments List">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No sovereign deployments yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.deployment_name}</span>{" "}
                <span className="text-gray-600">
                  ({it.runtime_engine}, {it.storage_backend}, {it.airgap_egress_policy}, chart{" "}
                  {it.helm_chart_version}, {it.status}, v{it.version})
                </span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleInspect(it.id)}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Inspect
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(it.id)}
                  className="rounded border border-red-300 px-2 py-1 text-xs text-red-700"
                >
                  Delete
                </button>
              </div>
            </li>
          ))
        )}
      </ul>

      {selected && (
        <div className="rounded border bg-gray-50 p-3 space-y-2 text-xs" aria-label="Deployment Inspector">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold">
              Inspecting {selected.deployment_name} ({selected.id})
            </h3>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="rounded border px-2 py-0.5 text-xs"
            >
              Close
            </button>
          </div>
          <p className="font-mono break-all">
            Attestation HMAC ({selected.attestation_valid ? "valid" : "invalid"}):{" "}
            {selected.attestation_hmac}
          </p>
          <pre className="overflow-x-auto rounded bg-white p-2 border font-mono">
            {selected.manifest_yaml}
          </pre>
          {selected.audits && selected.audits.length > 0 && (
            <div>
              <h4 className="font-medium mb-1">Air-Gap Egress Audits</h4>
              <ul className="space-y-1">
                {selected.audits.map((a) => (
                  <li key={a.id} className="font-mono">
                    {a.probe_target} — {a.compliance_status} (blocked={a.blocked_egress_count})
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default SovereignDeckStackPanel;
