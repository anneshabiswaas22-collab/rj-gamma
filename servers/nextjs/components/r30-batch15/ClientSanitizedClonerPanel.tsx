"use client";

import React, { useCallback, useState } from "react";

export interface ClientSanitizedClonerPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface SanitizedCloneRecord {
  id: string;
  source_deck_id: string;
  source_client_name: string;
  replacement_alias: string;
  sanitized_text: string;
  entity_redaction_count: number;
  zero_leak_verified: boolean;
  status: string;
  version: number;
}

export function ClientSanitizedClonerPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: ClientSanitizedClonerPanelProps) {
  const [items, setItems] = useState<SanitizedCloneRecord[]>([]);
  const [sourceDeckId, setSourceDeckId] = useState("deck-case-study-42");
  const [sourceClientName, setSourceClientName] = useState("Acme Corp");
  const [replacementAlias, setReplacementAlias] = useState("Global Retail Leader");
  const [sourceText, setSourceText] = useState(
    "Acme Corp saved $2.4M annually. Reach cfo@acmecorp.example for details."
  );
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f72/sanitized-clones`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} sanitized clone(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f72-ui-${Date.now()}` },
        body: JSON.stringify({
          source_deck_id: sourceDeckId,
          source_client_name: sourceClientName,
          replacement_alias: replacementAlias,
          source_text: sourceText,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Cloned ${created.source_deck_id} with ${created.entity_redaction_count} redaction(s) (zero-leak: ${created.zero_leak_verified}).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Clone failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted sanitized clone ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f72-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f72-heading" className="text-lg font-semibold">
            R30-F72: Client-Sanitized Case-Study Deck Cloner
          </h2>
          <p className="text-xs text-gray-600">
            Deterministically redact client names, emails, currency metrics, and logo references
            with zero-leak verification.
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
          Source Deck ID
          <input
            value={sourceDeckId}
            onChange={(e) => setSourceDeckId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Source Client Name
          <input
            value={sourceClientName}
            onChange={(e) => setSourceClientName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Replacement Alias
          <input
            value={replacementAlias}
            onChange={(e) => setReplacementAlias(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium md:col-span-3">
          Source Deck Text
          <textarea
            value={sourceText}
            onChange={(e) => setSourceText(e.target.value)}
            required
            rows={3}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Clone &amp; Sanitize Deck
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
              <span className="font-semibold">{item.replacement_alias}</span> [{item.source_deck_id}] —{" "}
              {item.entity_redaction_count} redaction(s), zero-leak:{" "}
              {item.zero_leak_verified ? "verified" : "failed"} (v{item.version})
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
