"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface DeterministicPdfExportPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface PdfExportArtifact {
  id: string;
  artifact_uri: string;
  content_sha256: string;
  size_bytes: number;
  brand_theme_id: string;
  created_at: string;
}

interface PdfExportJobResult {
  job_id: string;
  report_title: string;
  pdf_standard: string;
  status: string;
  version: number;
  page_count: number;
  compile_ms?: number;
  compile_sla_ok?: boolean;
  artifact?: PdfExportArtifact;
  artifacts?: PdfExportArtifact[];
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/r01-deterministic-pdf-branded-report-export";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): PdfExportJobResult[] {
  if (Array.isArray(payload)) return payload as PdfExportJobResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as PdfExportJobResult[];
    if (Array.isArray(obj.data)) return obj.data as PdfExportJobResult[];
    if (Array.isArray(obj.results)) return obj.results as PdfExportJobResult[];
  }
  return [];
}

export function DeterministicPdfExportPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: DeterministicPdfExportPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [reportTitle, setReportTitle] = useState("Q4 Executive Board Report");
  const [pdfStandard, setPdfStandard] = useState("PDF/A-2b");
  const [primaryHex, setPrimaryHex] = useState("#1E293B");
  const [accentHex, setAccentHex] = useState("#4F46E5");
  const [preset, setPreset] = useState("A4");
  const [jobs, setJobs] = useState<PdfExportJobResult[]>([]);
  const [job, setJob] = useState<PdfExportJobResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean, includeContentType = true) => {
      const headers: Record<string, string> = {};
      if (includeContentType) headers["Content-Type"] = "application/json";
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f24-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadJobs = useCallback(async () => {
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
      setJobs(list);
      if (list.length > 0) {
        setJob((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadJobs();
    }
  }, [authToken, apiKey, loadJobs]);

  const handleCreateJob = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          report_title: reportTitle,
          pdf_standard: pdfStandard,
          page_count: 1,
          brand_palette: {
            brand_theme_id: "atelier-default",
            primary_hex: primaryHex,
            accent_hex: accentHex,
            background_hex: "#FFFFFF",
          },
          page_geometry: { preset },
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as PdfExportJobResult;
        setJob(created);
        setJobs((prev) => [created, ...prev.filter((item) => item.job_id !== created.job_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleUpdateJob = async () => {
    if (!job) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${job.job_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: job.version,
          report_title: reportTitle,
          pdf_standard: pdfStandard,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as PdfExportJobResult;
        setJob(updated);
        setJobs((prev) => prev.map((item) => (item.job_id === updated.job_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Update failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleRender = async () => {
    if (!job) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${job.job_id}/render`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as PdfExportJobResult;
        setJob(updated);
        setJobs((prev) => prev.map((item) => (item.job_id === updated.job_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Render failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDownloadPdf = async () => {
    if (!job) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${job.job_id}/download`, {
        method: "GET",
        credentials: "include",
        headers: buildHeaders(false, false),
      });
      if (!res.ok) {
        setError(`Download failed (${res.status})`);
        return;
      }
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      const safeTitle = (job.report_title || job.job_id).replace(/[^a-zA-Z0-9._-]+/g, "_");
      anchor.download = `${safeTitle}.pdf`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!job) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${job.job_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = job.job_id;
        setJobs((prev) => prev.filter((item) => item.job_id !== deletedId));
        setJob(null);
        await loadJobs();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f24-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f24-heading" className="text-lg font-semibold text-slate-900">
        R30-F24: Deterministic PDF &amp; Branded Report Export
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic PDF/A-2b &amp; PDF/UA-2 layout compilation with validated brand palettes, page geometry, and SHA-256 content-addressable artifacts.
      </p>
      <form onSubmit={handleCreateJob} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="sm:col-span-2">
            <label htmlFor="f24-report-title" className="block text-xs font-medium text-slate-700">Report Title</label>
            <input
              id="f24-report-title"
              value={reportTitle}
              onChange={(e) => setReportTitle(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f24-standard" className="block text-xs font-medium text-slate-700">PDF Standard</label>
            <select
              id="f24-standard"
              value={pdfStandard}
              onChange={(e) => setPdfStandard(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            >
              <option value="PDF/A-2b">PDF/A-2b</option>
              <option value="PDF/UA-2">PDF/UA-2</option>
              <option value="PDF/A-2b+UA-2">PDF/A-2b+UA-2</option>
            </select>
          </div>
          <div>
            <label htmlFor="f24-preset" className="block text-xs font-medium text-slate-700">Page Geometry</label>
            <select
              id="f24-preset"
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            >
              <option value="A4">A4</option>
              <option value="LETTER">LETTER</option>
              <option value="SLIDE_16_9">SLIDE_16_9</option>
            </select>
          </div>
          <div>
            <label htmlFor="f24-primary-hex" className="block text-xs font-medium text-slate-700">Brand Hex</label>
            <input
              id="f24-primary-hex"
              value={primaryHex}
              onChange={(e) => setPrimaryHex(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 font-mono text-sm"
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Working..." : "Create Export Job"}
          </button>
          {(authToken || apiKey) && (
            <button
              type="button"
              onClick={() => void loadJobs()}
              disabled={loading}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh ({jobs.length})
            </button>
          )}
          {job && (
            <>
              <button
                type="button"
                onClick={handleUpdateJob}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700"
              >
                Update Job (v{job.version})
              </button>
              <button
                type="button"
                onClick={handleRender}
                disabled={loading}
                className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700"
              >
                Render Deterministic PDF
              </button>
              <button
                type="button"
                onClick={handleDownloadPdf}
                disabled={loading}
                className="rounded-md border border-sky-600 px-3 py-2 text-sm font-medium text-sky-700"
              >
                Download PDF
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700"
              >
                Delete Job
              </button>
            </>
          )}
        </div>
        <input type="hidden" value={accentHex} onChange={(e) => setAccentHex(e.target.value)} />
      </form>
      {error && (
        <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
          {error}
        </div>
      )}
      {jobs.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {jobs.map((item) => (
            <button
              key={item.job_id}
              type="button"
              onClick={() => setJob(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                job?.job_id === item.job_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.report_title} ({item.status})
            </button>
          ))}
        </div>
      )}
      {job && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {job.report_title} ({job.pdf_standard}) — <span className="font-mono">{job.status}</span> v{job.version}
          </div>
          {job.artifact && (
            <div className="mt-1 break-all font-mono text-xs text-slate-600">
              URI: {job.artifact.artifact_uri} | SHA-256: {job.artifact.content_sha256} | Size: {job.artifact.size_bytes}B
            </div>
          )}
          {typeof job.compile_ms === "number" && (
            <div className="mt-1 text-xs text-slate-600">
              Compile: {job.compile_ms}ms ({job.compile_sla_ok ? "SLA OK (<200ms)" : "SLA BREACH"})
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default DeterministicPdfExportPanel;
