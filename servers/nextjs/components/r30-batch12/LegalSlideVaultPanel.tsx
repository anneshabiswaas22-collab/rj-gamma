"use client";

import React, { useCallback, useEffect, useState } from "react";

interface LegalVaultItem {
  id: string;
  vault_key: string;
  title: string;
  legal_footer_text: string;
  legal_locked: boolean;
  linked_decks_count: number;
  content_sha256: string;
  status: string;
  version: number;
}

interface LegalSlideVaultPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/synced-corporate-slide-legal-footer-vault";

export function LegalSlideVaultPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: LegalSlideVaultPanelProps) {
  const [items, setItems] = useState<LegalVaultItem[]>([]);
  const [vaultKey, setVaultKey] = useState("corp-legal-footer-global");
  const [title, setTitle] = useState("Global Forward-Looking Disclaimer");
  const [legalFooterText, setLegalFooterText] = useState(
    "Confidential. Subject to corporate legal notice v2026."
  );
  const [targetDecks, setTargetDecks] = useState("deck-q4-board,deck-investor-roadshow");
  const [legalLocked, setLegalLocked] = useState(true);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load vault slides");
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
      const targetDeckIds = targetDecks
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f57-${Date.now()}` }),
        body: JSON.stringify({
          vault_key: vaultKey,
          title,
          legal_footer_text: legalFooterText,
          legal_locked: legalLocked,
          target_deck_ids: targetDeckIds,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg("Created legal-locked vault slide and propagated to target decks.");
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: LegalVaultItem) {
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({ expected_version: item.version, status: "archived" }),
      });
      if (!res.ok) throw new Error(`Update failed (${res.status})`);
      setStatusMsg(`Archived ${item.id}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(itemId: string) {
    setBusy(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${itemId}`, {
        method: "DELETE",
        headers: buildHeaders(),
      });
      if (!res.ok) throw new Error(`Delete failed (${res.status})`);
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
      aria-label="R30-F57 Synced Corporate Slide and Legal-Footer Vault"
      className="rounded-lg border p-4 space-y-4"
    >
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">
            R30-F57 — Synced Corporate Slide &amp; Legal-Footer Vault
          </h2>
          <p className="text-sm text-gray-600">
            Legal-locked corporate master slides and footers propagated across linked target decks.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="text-sm">
          Vault Key
          <input
            aria-label="Vault Key"
            value={vaultKey}
            onChange={(e) => setVaultKey(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Title
          <input
            aria-label="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm md:col-span-2">
          Legal Footer Text
          <textarea
            aria-label="Legal Footer Text"
            value={legalFooterText}
            onChange={(e) => setLegalFooterText(e.target.value)}
            rows={2}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Target Deck IDs (comma-separated)
          <input
            aria-label="Target Deck IDs"
            value={targetDecks}
            onChange={(e) => setTargetDecks(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="flex items-center gap-2 self-end pb-1.5 text-sm">
          <input
            type="checkbox"
            aria-label="Legal Locked"
            checked={legalLocked}
            onChange={(e) => setLegalLocked(e.target.checked)}
          />
          Lock legal footer against non-override edits
        </label>
        <div className="md:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Publishing..." : "Publish Vault Slide"}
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

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No legal-locked vault slides yet.</li>
        ) : (
          items.map((it) => (
            <li
              key={it.id}
              className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm"
            >
              <div>
                <span className="font-medium">{it.title}</span>{" "}
                <span className="text-gray-600">
                  ({it.vault_key}, {it.linked_decks_count} linked decks,{" "}
                  {it.legal_locked ? "locked" : "unlocked"}, {it.status}, v{it.version})
                </span>
                <p className="text-xs text-gray-500">{it.legal_footer_text}</p>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handleArchive(it)}
                  className="rounded border px-2 py-1 text-xs"
                >
                  Archive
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
    </section>
  );
}

export default LegalSlideVaultPanel;
