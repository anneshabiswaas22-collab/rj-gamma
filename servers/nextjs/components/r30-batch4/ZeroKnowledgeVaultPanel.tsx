"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface ZeroKnowledgeVaultPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface VaultResult {
  vault_id: string;
  vault_name: string;
  status: string;
  version: number;
  cipher_algorithm: string;
  ciphertext_b64: string;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/r08-zero-knowledge-e2ee-sensitive-vault-mode";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): VaultResult[] {
  if (Array.isArray(payload)) return payload as VaultResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as VaultResult[];
    if (Array.isArray(obj.data)) return obj.data as VaultResult[];
    if (Array.isArray(obj.results)) return obj.results as VaultResult[];
  }
  return [];
}

export function ZeroKnowledgeVaultPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: ZeroKnowledgeVaultPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [vaultName, setVaultName] = useState("board-mna-sensitive-deck");
  const [secretText, setSecretText] = useState("Confidential M&A projections");
  const [wrappingKey, setWrappingKey] = useState("MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=");
  const [vaults, setVaults] = useState<VaultResult[]>([]);
  const [vault, setVault] = useState<VaultResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) headers["Idempotency-Key"] = `f18-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      return headers;
    },
    [authToken, apiKey]
  );

  const loadVaults = useCallback(async () => {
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
      setVaults(list);
      if (list.length > 0) {
        setVault((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadVaults();
    }
  }, [authToken, apiKey, loadVaults]);

  const handleSeal = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({ vault_name: vaultName, plaintext_secret: secretText, client_wrapping_key_b64: wrappingKey }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Seal failed (${res.status})`));
      } else {
        const created = body as VaultResult;
        setVault(created);
        setVaults((prev) => [created, ...prev.filter((item) => item.vault_id !== created.vault_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleLock = async () => {
    if (!vault) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${vault.vault_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: vault.version, status: "LOCKED" }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as VaultResult;
        setVault(updated);
        setVaults((prev) => prev.map((item) => (item.vault_id === updated.vault_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Lock failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleShred = async () => {
    if (!vault) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${vault.vault_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = vault.vault_id;
        setVaults((prev) => prev.filter((item) => item.vault_id !== deletedId));
        setVault(null);
        await loadVaults();
      } else {
        setError(`Shred failed (${res.status})`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f18-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f18-heading" className="text-lg font-semibold text-slate-900">
        R30-F18: R08 Zero-Knowledge E2EE Sensitive Vault Mode
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Client-key-wrapped AES-256-GCM authenticated encryption with Zanzibar ReBAC access gating.
      </p>
      <form onSubmit={handleSeal} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="f18-vault-name" className="block text-xs font-medium text-slate-700">Vault Name</label>
            <input id="f18-vault-name" value={vaultName} onChange={(e) => setVaultName(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f18-wrapping-key" className="block text-xs font-medium text-slate-700">Client Wrapping Key (Base64)</label>
            <input id="f18-wrapping-key" type="password" value={wrappingKey} onChange={(e) => setWrappingKey(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
        </div>
        <div>
          <label htmlFor="f18-secret" className="block text-xs font-medium text-slate-700">Sensitive Payload</label>
          <textarea id="f18-secret" rows={2} value={secretText} onChange={(e) => setSecretText(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Sealing..." : "Seal with AES-256-GCM"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadVaults()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({vaults.length})
            </button>
          )}
          {vault && (
            <>
              <button type="button" onClick={handleLock} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Lock Vault (v{vault.version})
              </button>
              <button type="button" onClick={handleShred} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Crypto-Shred
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {vaults.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {vaults.map((item) => (
            <button
              key={item.vault_id}
              type="button"
              onClick={() => setVault(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                vault?.vault_id === item.vault_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.vault_name} ({item.status})
            </button>
          ))}
        </div>
      )}
      {vault && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">{vault.vault_name} — <span className="font-mono">{vault.status}</span> ({vault.cipher_algorithm})</div>
          <div className="mt-1 truncate font-mono text-xs text-slate-600">Ciphertext: {vault.ciphertext_b64}</div>
        </div>
      )}
    </section>
  );
}

export default ZeroKnowledgeVaultPanel;
