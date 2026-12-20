"use client";

import React, { useCallback, useEffect, useState } from "react";

interface AbmBatchJobItem {
  id: string;
  campaign_name: string;
  template_id: string;
  pages_per_deck: number;
  deck_count: number;
  cached_slots_used: boolean;
  estimated_duration_sec: number;
  throughput_decks_per_min: number;
  status: string;
  version: number;
}

interface Props {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT = "/api/v2/rj_gamma/programmatic-abm-batch-api";

export function AbmBatchApiPanel({ authToken = "", apiKey = "", baseUrl = "" }: Props) {
  const [items, setItems] = useState<AbmBatchJobItem[]>([]);
  const [campaignName, setCampaignName] = useState("q1-enterprise-abm");
  const [templateId, setTemplateId] = useState("tpl-exec-12p");
  const [pagesPerDeck, setPagesPerDeck] = useState(12);
  const [prospectDomains, setProspectDomains] = useState("acme.example, globex.example");
  const [cachedSlotsUsed, setCachedSlotsUsed] = useState(true);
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
      setErrorMsg(err instanceof Error ? err.message : "Failed to load ABM batch jobs");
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
      const domains = prospectDomains
        .split(",")
        .map((d) => d.trim())
        .filter(Boolean);
      const prospects = domains.map((domain) => ({
        prospect_domain: domain,
        variables: { company: domain.split(".")[0] },
      }));
      const res = await fetch(`${baseUrl}${ENDPOINT}`, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": `f49-${Date.now()}` }),
        body: JSON.stringify({
          campaign_name: campaignName,
          template_id: templateId,
          pages_per_deck: pagesPerDeck,
          cached_slots_used: cachedSlotsUsed,
          prospects,
        }),
      });
      if (!res.ok) throw new Error(`Create failed (${res.status})`);
      setStatusMsg(`Queued ABM batch job for ${prospects.length} prospect(s).`);
      await loadItems();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive(item: AbmBatchJobItem) {
    setBusy(true);
    setErrorMsg("");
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
    <section aria-label="R30-F49 Programmatic ABM Batch API" className="rounded-lg border p-4 space-y-4">
      <header className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">R30-F49 — Programmatic 1,000-Deck/Min ABM Batch API</h2>
          <p className="text-sm text-gray-600">
            Cached template-slot batch generation with tenant-isolated prospect items and throughput SLA enforcement.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="text-sm">
          Campaign Name
          <input
            aria-label="Campaign Name"
            value={campaignName}
            onChange={(e) => setCampaignName(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Template ID
          <input
            aria-label="Template ID"
            value={templateId}
            onChange={(e) => setTemplateId(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="text-sm">
          Pages per Deck
          <input
            aria-label="Pages per Deck"
            type="number"
            min={1}
            max={60}
            value={pagesPerDeck}
            onChange={(e) => setPagesPerDeck(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1"
          />
        </label>
        <label className="text-sm">
          Prospect Domains (comma-separated)
          <input
            aria-label="Prospect Domains"
            value={prospectDomains}
            onChange={(e) => setProspectDomains(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1"
            required
          />
        </label>
        <label className="flex items-center gap-2 text-sm md:col-span-4">
          <input
            aria-label="Use cached template slots"
            type="checkbox"
            checked={cachedSlotsUsed}
            onChange={(e) => setCachedSlotsUsed(e.target.checked)}
          />
          Use cached template slots (required for &ge; 1,000 decks/min SLA)
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-black px-4 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Queueing..." : "Create ABM Batch Job"}
          </button>
        </div>
      </form>

      {statusMsg && <p role="status" className="text-sm text-green-700">{statusMsg}</p>}
      {errorMsg && <p role="alert" className="text-sm text-red-700">{errorMsg}</p>}

      <ul className="divide-y rounded border">
        {items.length === 0 ? (
          <li className="p-3 text-sm text-gray-500">No ABM batch jobs queued yet.</li>
        ) : (
          items.map((it) => (
            <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <div>
                <span className="font-medium">{it.campaign_name} / {it.template_id}</span>{" "}
                <span className="text-gray-600">
                  ({it.status}, decks: {it.deck_count}, {it.throughput_decks_per_min} decks/min, est: {it.estimated_duration_sec}s, v{it.version})
                </span>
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

export default AbmBatchApiPanel;
