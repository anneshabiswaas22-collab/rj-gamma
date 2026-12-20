"use client";

import React, { useCallback, useState } from "react";

export interface WcagAccessibilityAuditorPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface WcagAuditRecord {
  id: string;
  deck_id: string;
  slide_index: number;
  fg_hex: string;
  bg_hex: string;
  contrast_ratio: number;
  wcag_aa_passed: boolean;
  missing_alt_count: number;
  reading_order_valid: boolean;
  pdf_ua2_ready: boolean;
  status: string;
  version: number;
}

export function WcagAccessibilityAuditorPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: WcagAccessibilityAuditorPanelProps) {
  const [items, setItems] = useState<WcagAuditRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-board");
  const [slideIndex, setSlideIndex] = useState(0);
  const [fgHex, setFgHex] = useState("#111827");
  const [bgHex, setBgHex] = useState("#FFFFFF");
  const [missingAltCount, setMissingAltCount] = useState(0);
  const [readingOrderValid, setReadingOrderValid] = useState(true);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f66/wcag-audits`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} WCAG audit(s).`);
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
        headers: { ...buildHeaders(), "Idempotency-Key": `f66-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          slide_index: slideIndex,
          fg_hex: fgHex,
          bg_hex: bgHex,
          missing_alt_count: missingAltCount,
          reading_order_valid: readingOrderValid,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Audited ${created.id}: ${created.contrast_ratio}:1 contrast (${created.wcag_aa_passed ? "AA pass" : "AA fail"}).`,
      );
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
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted audit ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f66-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f66-heading" className="text-lg font-semibold">
            R30-F66: WCAG 2.2 AA Slide Accessibility Auditor
          </h2>
          <p className="text-xs text-gray-600">
            Audit slide color contrast, missing alt text, reading order, and PDF/UA-2 readiness.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-6">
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
          Slide #
          <input
            type="number"
            min={0}
            value={slideIndex}
            onChange={(e) => setSlideIndex(Number(e.target.value))}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Foreground Hex
          <input
            value={fgHex}
            onChange={(e) => setFgHex(e.target.value)}
            pattern="^#[0-9A-Fa-f]{6}$"
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Background Hex
          <input
            value={bgHex}
            onChange={(e) => setBgHex(e.target.value)}
            pattern="^#[0-9A-Fa-f]{6}$"
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Missing Alt Count
          <input
            type="number"
            min={0}
            value={missingAltCount}
            onChange={(e) => setMissingAltCount(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="flex items-end gap-2 pb-1 text-xs font-medium">
          <input
            type="checkbox"
            checked={readingOrderValid}
            onChange={(e) => setReadingOrderValid(e.target.checked)}
          />
          Reading order valid
        </label>
        <div className="md:col-span-6">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Run WCAG 2.2 AA Audit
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
              <span className="font-semibold">
                {item.deck_id} (Slide {item.slide_index})
              </span>{" "}
              — {item.fg_hex} on {item.bg_hex} ({item.contrast_ratio}:1){" "}
              {item.wcag_aa_passed ? "AA Pass" : "AA Fail"} | Missing alt: {item.missing_alt_count} |{" "}
              {item.pdf_ua2_ready ? "PDF/UA-2 Ready" : "Needs Fix"}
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
