"use client";

import React, { useCallback, useState } from "react";

export interface E2eeBoardVaultPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface E2eeVaultRecord {
  id: string;
  deck_id: string;
  vault_name: string;
  mls_group_id: string;
  mls_epoch: number;
  cipher_suite: string;
  zdr_enforced: boolean;
  ciphertext_sha256: string;
  status: string;
  version: number;
}

const DEFAULT_NONCE_HEX = "00112233445566778899aabb";
const DEFAULT_AUTH_TAG_HEX = "0123456789abcdef0123456789abcdef";

export function E2eeBoardVaultPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: E2eeBoardVaultPanelProps) {
  const [items, setItems] = useState<E2eeVaultRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-ma-vault");
  const [vaultName, setVaultName] = useState("Project Aurora Board Vault");
  const [mlsGroupId, setMlsGroupId] = useState("mls-grp-aurora-2026");
  const [cipherSuite, setCipherSuite] = useState<
    "AES-256-GCM" | "MLS_128_DHKEMX25519_AES128GCM_SHA256"
  >("AES-256-GCM");
  const [nonceHex, setNonceHex] = useState(DEFAULT_NONCE_HEX);
  const [authTagHex, setAuthTagHex] = useState(DEFAULT_AUTH_TAG_HEX);
  const [ciphertextB64, setCiphertextB64] = useState("c2VhbGVkLWJvYXJkLW1lbW8=");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f68/e2ee-board-vaults`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} E2EE vault(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f68-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          vault_name: vaultName,
          mls_group_id: mlsGroupId,
          mls_epoch: 1,
          cipher_suite: cipherSuite,
          zdr_enforced: true,
          nonce_hex: nonceHex,
          auth_tag_hex: authTagHex,
          ciphertext_b64: ciphertextB64,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(`Sealed E2EE vault ${created.id} (epoch ${created.mls_epoch}).`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted E2EE vault ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f68-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f68-heading" className="text-lg font-semibold">
            R30-F68: Zero-Retention E2EE Board &amp; M&amp;A Vault
          </h2>
          <p className="text-xs text-gray-600">
            Seal client-encrypted AES-256-GCM or MLS envelopes with strict zero-data-retention enforcement.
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
          Deck ID
          <input
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Vault Name
          <input
            value={vaultName}
            onChange={(e) => setVaultName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          MLS Group ID
          <input
            value={mlsGroupId}
            onChange={(e) => setMlsGroupId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Cipher Suite
          <select
            value={cipherSuite}
            onChange={(e) =>
              setCipherSuite(
                e.target.value as "AES-256-GCM" | "MLS_128_DHKEMX25519_AES128GCM_SHA256"
              )
            }
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="AES-256-GCM">AES-256-GCM</option>
            <option value="MLS_128_DHKEMX25519_AES128GCM_SHA256">
              MLS_128_DHKEMX25519_AES128GCM_SHA256
            </option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Nonce (24 hex chars)
          <input
            value={nonceHex}
            onChange={(e) => setNonceHex(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
          />
        </label>
        <label className="text-xs font-medium">
          GCM Auth Tag (32 hex chars)
          <input
            value={authTagHex}
            onChange={(e) => setAuthTagHex(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
          />
        </label>
        <label className="text-xs font-medium md:col-span-3">
          Ciphertext (Base64)
          <input
            value={ciphertextB64}
            onChange={(e) => setCiphertextB64(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 font-mono text-xs"
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Seal E2EE Vault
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
          <li
            key={item.id}
            className="flex items-center justify-between rounded border p-2 text-xs"
          >
            <div>
              <span className="font-semibold">{item.vault_name}</span> ({item.cipher_suite},
              epoch {item.mls_epoch}, v{item.version}) — ZDR:{" "}
              {item.zdr_enforced ? "ON" : "OFF"} — SHA-256:{" "}
              <code className="font-mono">{item.ciphertext_sha256.slice(0, 12)}…</code>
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
