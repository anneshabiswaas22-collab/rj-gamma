"use client";

import React, { useCallback, useState } from "react";

export interface CobrandThemeRestylerPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface CobrandRestyleRecord {
  id: string;
  deck_id: string;
  prospect_name: string;
  theme_mode: "light" | "dark";
  prospect_accent_hex: string;
  prospect_logo_url: string | null;
  master_lock_respected: boolean;
  swap_count: number;
  status: string;
  version: number;
}

export function CobrandThemeRestylerPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: CobrandThemeRestylerPanelProps) {
  const [items, setItems] = useState<CobrandRestyleRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-pitch");
  const [prospectName, setProspectName] = useState("Northwind Corp");
  const [themeMode, setThemeMode] = useState<"light" | "dark">("dark");
  const [accentHex, setAccentHex] = useState("#10B981");
  const [logoUrl, setLogoUrl] = useState("");
  const [masterLock, setMasterLock] = useState(true);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f74/cobrand-restyles`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} co-brand restyle(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f74-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          prospect_name: prospectName,
          theme_mode: themeMode,
          prospect_accent_hex: accentHex,
          prospect_logo_url: logoUrl.trim() || null,
          master_lock_respected: masterLock,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Applied ${created.swap_count} token swaps (${created.theme_mode}) for ${created.prospect_name}.`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Restyle failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleToggleMode = async (item: CobrandRestyleRecord) => {
    setLoading(true);
    const nextMode = item.theme_mode === "dark" ? "light" : "dark";
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          theme_mode: nextMode,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Switched ${item.prospect_name} to ${nextMode} mode.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Update failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted co-brand restyle ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f74-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f74-heading" className="text-lg font-semibold">
            R30-F74: 1-Click Co-Brand &amp; Dark/Light Restyler
          </h2>
          <p className="text-xs text-gray-600">
            Apply prospect accent colors, optional logos, and light/dark semantic token swaps while preserving master brand locks.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-5">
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
          Prospect Name
          <input
            value={prospectName}
            onChange={(e) => setProspectName(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Theme Mode
          <select
            value={themeMode}
            onChange={(e) => setThemeMode(e.target.value as "light" | "dark")}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Accent Hex
          <input
            value={accentHex}
            onChange={(e) => setAccentHex(e.target.value)}
            pattern="^#[0-9A-Fa-f]{6}$"
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Prospect Logo URL
          <input
            value={logoUrl}
            onChange={(e) => setLogoUrl(e.target.value)}
            placeholder="https://cdn.example.com/logo.svg"
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="flex items-center gap-4 md:col-span-5">
          <label className="flex items-center gap-1.5 text-xs font-medium">
            <input
              type="checkbox"
              checked={masterLock}
              onChange={(e) => setMasterLock(e.target.checked)}
            />
            Respect Master Brand Lock
          </label>
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Apply Co-Brand Restyle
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
              <span className="font-semibold">{item.prospect_name}</span> ({item.deck_id}) [{item.theme_mode}] —{" "}
              {item.prospect_accent_hex}, {item.swap_count} swaps, v{item.version}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => handleToggleMode(item)}
                disabled={loading}
                className="rounded border px-2 py-0.5 hover:bg-gray-100"
              >
                Toggle Mode
              </button>
              <button
                type="button"
                onClick={() => handleDelete(item.id)}
                disabled={loading}
                className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
