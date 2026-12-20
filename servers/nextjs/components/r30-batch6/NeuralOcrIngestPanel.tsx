"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface NeuralOcrIngestPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface OcrJobItem {
  id: string;
  filename: string;
  mime_type: string;
  ocr_engine: string;
  status: string;
  version: number;
  page_count: number;
  avg_confidence: number;
  markdown_output: string;
}

export function NeuralOcrIngestPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: NeuralOcrIngestPanelProps) {
  const [filename, setFilename] = useState("q4-financials.pdf");
  const [pageText, setPageText] = useState(
    "Revenue Summary\n| Quarter | ARR |\n| Q3 | $4.2M |\n| Q4 | $5.8M |"
  );
  const [engine, setEngine] = useState<"auto" | "tesseract" | "surya" | "paddle" | "minicpm_v">("auto");
  const [items, setItems] = useState<OcrJobItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/r34-neural-ocr-r43-attachment-ingestion`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const h: Record<string, string> = {};
      if (includeJson) h["Content-Type"] = "application/json";
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadJobs = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: OcrJobItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load OCR jobs");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadJobs();
  }, [loadJobs]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const idem = `r30-f30-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          filename,
          mime_type: "application/pdf",
          raw_text_pages: [pageText],
          preferred_engine: engine,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      setNotice("OCR ingestion job completed.");
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleArchive = async (item: OcrJobItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: "ARCHIVED" }),
    });
    if (!res.ok) {
      setError(`Update failed: HTTP ${res.status}`);
      return;
    }
    await loadJobs();
  };

  const handleDownloadMarkdown = async (item: OcrJobItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}/markdown`, {
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Markdown export failed: HTTP ${res.status}`);
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${item.id}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDelete = async (id: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${id}`, {
      method: "DELETE",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Delete failed: HTTP ${res.status}`);
      return;
    }
    await loadJobs();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F30 — Neural OCR &amp; Attachment Ingestion
          </h2>
          <p className="text-xs text-slate-500">
            Confidence-routed Tesseract / Surya / Paddle / MiniCPM-V extraction with normalized bounding boxes &amp; Markdown tables.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadJobs()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <input
            aria-label="Attachment filename"
            value={filename}
            onChange={(e) => setFilename(e.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="Filename (e.g. report.pdf)"
          />
          <select
            aria-label="OCR engine"
            value={engine}
            onChange={(e) =>
              setEngine(e.target.value as "auto" | "tesseract" | "surya" | "paddle" | "minicpm_v")
            }
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          >
            <option value="auto">Auto (Confidence-Routed)</option>
            <option value="tesseract">Tesseract Fast-Path</option>
            <option value="surya">Surya Table-Aware</option>
            <option value="paddle">Paddle Long-Doc</option>
            <option value="minicpm_v">MiniCPM-V Vision</option>
          </select>
        </div>
        <textarea
          aria-label="Document page content"
          rows={3}
          value={pageText}
          onChange={(e) => setPageText(e.target.value)}
          className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm font-mono"
        />
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Extracting..." : "Run Neural OCR"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}
      {notice && <p className="mt-3 text-xs font-medium text-emerald-700">{notice}</p>}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
            <div>
              <span className="font-semibold text-slate-900">{item.filename}</span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.ocr_engine} · {item.status} · v{item.version} · conf {item.avg_confidence}
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleDownloadMarkdown(item)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Export .md
              </button>
              <button
                type="button"
                onClick={() => void handleArchive(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Archive
              </button>
              <button
                type="button"
                onClick={() => void handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
