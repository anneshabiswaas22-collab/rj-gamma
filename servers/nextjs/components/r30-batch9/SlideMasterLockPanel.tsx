"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface SlideMasterLockPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface SlideMasterItem {
  id: string;
  template_name: string;
  file_format: ".potx" | ".pptx";
  master_xml_sha256: string;
  locked_slots: string[];
  exotic_xml_fallback: boolean;
  master_intact_pct: number;
  status: string;
  version: number;
  audits?: Array<{ id: string; slot_name: string; action: string; fallback_used: boolean }>;
}

const API_PATH = "/api/v2/rj_gamma/lossless-potx-pptx-slide-master-lock";

export function SlideMasterLockPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: SlideMasterLockPanelProps) {
  const [templateName, setTemplateName] = useState("Enterprise-Deck-Master");
  const [fileFormat, setFileFormat] = useState<".potx" | ".pptx">(".potx");
  const [lockedSlotsInput, setLockedSlotsInput] = useState("title,body,footer");
  const [exoticFallback, setExoticFallback] = useState(false);

  const [items, setItems] = useState<SlideMasterItem[]>([]);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingName, setEditingName] = useState("");
  const [editingStatus, setEditingStatus] = useState("VERIFIED");

  const [loading, setLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}${API_PATH}`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const headers: Record<string, string> = {};
      if (includeJson) headers["Content-Type"] = "application/json";
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
      return headers;
    },
    [authToken, apiKey]
  );

  const loadItems = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`Load failed: HTTP ${res.status}`);
      const data = (await res.json()) as { items?: SlideMasterItem[] };
      setItems(data.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load slide masters");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const idem = `r30-f41-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const lockedSlots = lockedSlotsInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          template_name: templateName.trim(),
          file_format: fileFormat,
          locked_slots: lockedSlots,
          exotic_xml_fallback: exoticFallback,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setStatusMessage(`Created slide-master lock for ${templateName.trim()}.`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const beginEdit = (item: SlideMasterItem) => {
    setEditingId(item.id);
    setEditingName(item.template_name);
    setEditingStatus(item.status);
    setError(null);
    setStatusMessage(null);
  };

  const handleUpdate = async (item: SlideMasterItem) => {
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(true),
        body: JSON.stringify({
          expected_version: item.version,
          template_name: editingName.trim() || item.template_name,
          status: editingStatus,
        }),
      });
      if (!res.ok) throw new Error(`Update failed: HTTP ${res.status}`);
      setEditingId(null);
      setStatusMessage(`Updated ${item.id} to v${item.version + 1}.`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${endpoint}/${id}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (!res.ok) throw new Error(`Delete failed: HTTP ${res.status}`);
      setStatusMessage(`Deleted slide-master lock ${id}.`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f41-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="r30-f41-heading" className="text-lg font-semibold text-slate-900">
            R30-F41 — Lossless .potx/.pptx Slide-Master Lock
          </h2>
          <p className="text-xs text-slate-500">
            Locks OOXML slide-master XML via SHA-256 checksums with slot-constrained fills and exotic-XML fallback controls.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadItems()}
          disabled={loading}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="f41-template-name" className="text-xs font-medium text-slate-700">
            Template Name
          </label>
          <input
            id="f41-template-name"
            type="text"
            required
            value={templateName}
            onChange={(e) => setTemplateName(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="f41-file-format" className="text-xs font-medium text-slate-700">
            Format
          </label>
          <select
            id="f41-file-format"
            value={fileFormat}
            onChange={(e) => setFileFormat(e.target.value as ".potx" | ".pptx")}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          >
            <option value=".potx">.potx</option>
            <option value=".pptx">.pptx</option>
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="f41-locked-slots" className="text-xs font-medium text-slate-700">
            Locked Slots (CSV)
          </label>
          <input
            id="f41-locked-slots"
            type="text"
            value={lockedSlotsInput}
            onChange={(e) => setLockedSlotsInput(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <label className="flex items-center gap-2 pb-1.5 text-xs text-slate-700">
          <input
            type="checkbox"
            checked={exoticFallback}
            onChange={(e) => setExoticFallback(e.target.checked)}
          />
          Exotic XML fallback
        </label>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Saving..." : "Lock Template"}
        </button>
      </form>

      {statusMessage && (
        <p role="status" className="mt-3 text-xs font-medium text-emerald-700">
          {statusMessage}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200" aria-label="Locked slide masters">
        {items.map((item) => (
          <li
            key={item.id}
            className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
          >
            {editingId === item.id ? (
              <div className="flex flex-wrap items-center gap-2">
                <input
                  aria-label="Edit template name"
                  type="text"
                  value={editingName}
                  onChange={(e) => setEditingName(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-xs"
                />
                <select
                  aria-label="Edit status"
                  value={editingStatus}
                  onChange={(e) => setEditingStatus(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-xs"
                >
                  <option value="LOCKED">LOCKED</option>
                  <option value="VERIFIED">VERIFIED</option>
                  <option value="FALLBACK_APPLIED">FALLBACK_APPLIED</option>
                  <option value="ARCHIVED">ARCHIVED</option>
                </select>
                <button
                  type="button"
                  onClick={() => void handleUpdate(item)}
                  disabled={loading}
                  className="rounded border border-emerald-400 px-2 py-1 text-emerald-700 hover:bg-emerald-50"
                >
                  Save
                </button>
                <button
                  type="button"
                  onClick={() => setEditingId(null)}
                  className="rounded border border-slate-300 px-2 py-1 text-slate-600 hover:bg-slate-50"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <>
                <div className="space-y-0.5">
                  <div>
                    <span className="font-semibold text-slate-900">{item.template_name}</span>{" "}
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                      {item.file_format} · {item.status} · v{item.version} · {item.master_intact_pct}% intact
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-500">
                    SHA-256: {item.master_xml_sha256.slice(0, 16)}… · Slots: {item.locked_slots.join(", ")}
                  </div>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => beginEdit(item)}
                    className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(item.id)}
                    className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
                  >
                    Delete
                  </button>
                </div>
              </>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
