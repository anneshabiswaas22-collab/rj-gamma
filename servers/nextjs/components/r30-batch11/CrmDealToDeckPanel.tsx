"use client";

import React, { useCallback, useEffect, useState } from "react";

interface CrmDealDeckItem {
  id: string;
  deal_id: string;
  account_name: string;
  r10_call_summary_id: string;
  crm_data_sparse: boolean;
  clarifying_questions: string[];
  generation_latency_sec: number;
  rebac_deal_perm_verified: boolean;
  status: string;
  version: number;
}

interface CrmDealToDeckPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/bidirectional-r26-crm-deal-to-deck-engine";

export function CrmDealToDeckPanel({ authToken = "", apiKey = "", baseUrl = "" }: CrmDealToDeckPanelProps) {
  const [items, setItems] = useState<CrmDealDeckItem[]>([]);
  const [dealId, setDealId] = useState("deal-r26-1001");
  const [accountName, setAccountName] = useState("Acme Enterprise");
  const [callSummaryId, setCallSummaryId] = useState("r10-call-901");
  const [crmDataSparse, setCrmDataSparse] = useState(false);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load CRM deal decks");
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
        headers: buildHeaders({ "Idempotency-Key": `f53-${Date.now()}` }),
        body: JSON.stringify({
          deal_id: dealId,
          account_name: accountName,
          r10_call_summary_id: callSummaryId,
          crm_data_sparse: crmDataSparse,
          rebac_deal_perm_verified: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(
        crmDataSparse
          ? "Created deal deck request with 3 clarifying rep questions."
          : "Synthesized pain-to-value sales deck from R26 CRM deal."
      );
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleSyncBack(item: CrmDealDeckItem) {
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          sync_direction: "deck_to_crm",
          status: "synced",
        }),
      });
      if (!res.ok) throw new Error(`Sync failed (${res.status})`);
      setStatusMsg(`Synced ${item.id} back to CRM.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Sync failed");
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
      setStatusMsg(`Deleted ${itemId}.`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="R30-F53 Bidirectional R26 CRM Deal-to-Deck Engine" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F53 — Bidirectional R26 CRM Deal-to-Deck Engine</h2>
          <p className="text-sm text-gray-600">
            Synthesize pain-to-value sales decks from R26 CRM deals and R10 call summaries with two-way sync.
          </p>
        </div>
        <button type="button" onClick={() => void loadItems()} className="rounded border px-3 py-1 text-sm">
          Refresh
        </button>
      </header>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="text-sm">
          Deal ID
          <input
            aria-label="Deal ID"
            value={dealId}
            onChange={(e) => setDealId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Account Name
          <input
            aria-label="Account Name"
            value={accountName}
            onChange={(e) => setAccountName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          R10 Call Summary ID
          <input
            aria-label="R10 Call Summary ID"
            value={callSummaryId}
            onChange={(e) => setCallSummaryId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="flex items-center gap-2 pt-5 text-sm">
          <input
            type="checkbox"
            checked={crmDataSparse}
            onChange={(e) => setCrmDataSparse(e.target.checked)}
          />
          Sparse CRM Context
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Synthesizing..." : "Generate Deal Deck"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No CRM deal-to-deck records yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="space-y-2 p-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-medium">{it.account_name}</span>{" "}
                  <span className="text-gray-600">
                    ({it.deal_id}, {it.generation_latency_sec}s, {it.status}, v{it.version})
                  </span>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleSyncBack(it)}
                    className="rounded border px-2 py-1 text-xs"
                  >
                    Sync to CRM
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(it.id)}
                    className="rounded border border-red-300 px-2 py-1 text-xs text-red-700"
                  >
                    Delete
                  </button>
                </div>
              </div>
              {it.clarifying_questions?.length > 0 && (
                <ol className="list-decimal pl-5 text-xs text-amber-800">
                  {it.clarifying_questions.map((q, idx) => (
                    <li key={idx}>{q}</li>
                  ))}
                </ol>
              )}
            </li>
          ))
        )}
      </ul>
    </section>
  );
}

export default CrmDealToDeckPanel;
