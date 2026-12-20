"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface PptxUsageSummary {
  tenant_id: string;
  total_tokens_consumed: number;
  total_slides_compiled: number;
}

export interface PptxJobSpec {
  title: string;
  source_markdown: string;
  max_slides: number;
  theme_kit_id?: string | null;
  editable_xml_mode: boolean;
}

export interface PptxJobBlueprint {
  schema_version?: string;
  deck_title?: string;
  slide_count: number;
  editable_xml_mode?: boolean;
  fallback_mode?: string | null;
  tokens_estimated: number;
}

export interface PptxJobRecord {
  schema_version?: string;
  feature_id?: string;
  resource_id: string;
  tenant_id?: string;
  idempotency_key?: string;
  status: string;
  version: number;
  cache_hit?: boolean;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  server_latency_ms?: number;
  spec: PptxJobSpec;
  blueprint: PptxJobBlueprint;
  created_at?: string;
  updated_at?: string;
}

export interface PromptToPptxEnginePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

const ENDPOINT_SLUG = "/api/v2/rj_gamma/prompt-doc-to-editable-pptx-engine";

function buildHeaders(
  authToken?: string,
  apiKey?: string,
  includeIdempotency?: boolean,
): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  if (apiKey) {
    headers["X-API-Key"] = apiKey;
  }
  if (includeIdempotency) {
    headers["Idempotency-Key"] = `r30-f02-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  }
  return headers;
}

export function PromptToPptxEnginePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: PromptToPptxEnginePanelProps): React.ReactElement {
  const [usage, setUsage] = useState<PptxUsageSummary | null>(null);
  const [jobs, setJobs] = useState<PptxJobRecord[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [streamPreview, setStreamPreview] = useState<{ jobId: string; payload: string } | null>(
    null,
  );

  // Create form state matching PromptToPptxCreateRequest
  const [title, setTitle] = useState<string>("");
  const [sourceMarkdown, setSourceMarkdown] = useState<string>(
    "# Executive Summary\n- Revenue grew 24% YoY\n# Roadmap\n- Ship editable PPTX engine",
  );
  const [maxSlides, setMaxSlides] = useState<number>(10);
  const [themeKitId, setThemeKitId] = useState<string>("");
  const [editableXmlMode, setEditableXmlMode] = useState<boolean>(true);

  // Lookup by ID state (F02 router exposes GET /usage and GET /{job_id})
  const [lookupId, setLookupId] = useState<string>("");

  const loadUsage = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/usage`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to load PPTX usage (HTTP ${res.status})`);
      }
      setUsage((await res.json()) as PptxUsageSummary);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load PPTX engine usage");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, baseUrl]);

  useEffect(() => {
    void loadUsage();
  }, [loadUsage]);

  const upsertJob = (job: PptxJobRecord) => {
    setJobs((prev) => {
      const exists = prev.some((item) => item.resource_id === job.resource_id);
      if (exists) {
        return prev.map((item) => (item.resource_id === job.resource_id ? job : item));
      }
      return [job, ...prev];
    });
  };

  const handleCompile = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedTitle = title.trim();
    const trimmedMd = sourceMarkdown.trim();
    if (!trimmedTitle || trimmedMd.length < 10) {
      setError("Title is required and source markdown must be at least 10 characters.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        spec: {
          title: trimmedTitle,
          source_markdown: trimmedMd,
          max_slides: maxSlides,
          theme_kit_id: themeKitId.trim() || null,
          editable_xml_mode: editableXmlMode,
        },
      };

      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "POST",
        headers: buildHeaders(authToken, apiKey, true),
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to compile PPTX deck (HTTP ${res.status})`);
      }
      const created = (await res.json()) as PptxJobRecord;
      upsertJob(created);
      setTitle("");
      setNotice(
        `Compiled "${created.spec.title}" (${created.blueprint.slide_count} slides, v${created.version}).`,
      );
      await loadUsage();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to compile PPTX deck");
    } finally {
      setSubmitting(false);
    }
  };

  const handleLookupJob = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const id = lookupId.trim();
    if (!id) {
      return;
    }
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${id}`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Job lookup failed (HTTP ${res.status})`);
      }
      const job = (await res.json()) as PptxJobRecord;
      upsertJob(job);
      setLookupId("");
      setNotice(`Loaded job ${job.resource_id} (v${job.version}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load PPTX job");
    } finally {
      setBusyId(null);
    }
  };

  const handlePatchJob = async (job: PptxJobRecord) => {
    setBusyId(job.resource_id);
    setError(null);
    setNotice(null);
    try {
      const updatedTitle = job.spec.title.endsWith("(Revised)")
        ? job.spec.title
        : `${job.spec.title} (Revised)`;
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${job.resource_id}`, {
        method: "PATCH",
        headers: buildHeaders(authToken, apiKey),
        body: JSON.stringify({
          expected_version: job.version,
          title: updatedTitle.slice(0, 160),
          source_markdown: `${job.spec.source_markdown}\n\n# Update v${job.version + 1}\n- Recompiled via panel`,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Update failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as PptxJobRecord;
      upsertJob(updated);
      setNotice(`Updated "${updated.spec.title}" to v${updated.version}.`);
      await loadUsage();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update PPTX job");
    } finally {
      setBusyId(null);
    }
  };

  const handleStreamArtifact = async (job: PptxJobRecord) => {
    setBusyId(job.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${job.resource_id}/stream`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Stream fetch failed (HTTP ${res.status})`);
      }
      const payload = await res.text();
      setStreamPreview({ jobId: job.resource_id, payload: payload.trim() });
      setNotice(`Loaded SSE blueprint event for ${job.resource_id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch job stream");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteJob = async (job: PptxJobRecord) => {
    setBusyId(job.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${job.resource_id}`, {
        method: "DELETE",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Delete failed (HTTP ${res.status})`);
      }
      setJobs((prev) => prev.filter((item) => item.resource_id !== job.resource_id));
      if (streamPreview?.jobId === job.resource_id) {
        setStreamPreview(null);
      }
      setNotice(`Deleted job ${job.resource_id} (immutable usage ledger preserved).`);
      await loadUsage();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete PPTX job");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      role="region"
      aria-label="Prompt to Editable PPTX Engine"
      aria-busy={loading || submitting}
      className="rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-sm"
    >
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            Prompt/Doc-to-Editable PPTX Engine (R30-F02)
          </h2>
          <p className="text-xs text-slate-500">
            Deterministic OOXML blueprint compilation with immutable token/slide usage accounting.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadUsage()}
          disabled={loading}
          aria-label="Refresh PPTX usage ledger"
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Refreshing..." : "Refresh Usage"}
        </button>
      </header>

      {usage && (
        <div
          className="mb-5 grid grid-cols-2 gap-3"
          aria-label="PPTX compilation usage metrics"
        >
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <p className="text-xs text-slate-500">Immutable Tokens Consumed</p>
            <p className="text-xl font-bold text-slate-900">{usage.total_tokens_consumed}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <p className="text-xs text-slate-500">Editable Slides Compiled</p>
            <p className="text-xl font-bold text-slate-900">{usage.total_slides_compiled}</p>
          </div>
        </div>
      )}

      <form
        onSubmit={(e) => void handleCompile(e)}
        aria-label="Compile editable PPTX deck"
        className="mb-4 grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2"
      >
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Deck Title
          <input
            type="text"
            required
            maxLength={160}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Q4 Board Review"
            aria-label="Deck title"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
            Max Slides
            <input
              type="number"
              min={1}
              max={50}
              value={maxSlides}
              onChange={(e) => setMaxSlides(Math.max(1, Math.min(50, Number(e.target.value) || 1)))}
              aria-label="Max slides"
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
            />
          </label>

          <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
            Theme Kit ID (optional)
            <input
              type="text"
              maxLength={128}
              value={themeKitId}
              onChange={(e) => setThemeKitId(e.target.value)}
              placeholder="f01_..."
              aria-label="Theme kit ID"
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
            />
          </label>
        </div>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2">
          Source Markdown
          <textarea
            required
            minLength={10}
            rows={3}
            value={sourceMarkdown}
            onChange={(e) => setSourceMarkdown(e.target.value)}
            aria-label="Source markdown"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
          />
        </label>

        <div className="flex flex-wrap items-center justify-between gap-2 sm:col-span-2">
          <label className="flex items-center gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={editableXmlMode}
              onChange={(e) => setEditableXmlMode(e.target.checked)}
              aria-label="Editable OOXML mode"
            />
            Editable OOXML shapes mode
          </label>

          <button
            type="submit"
            disabled={submitting}
            aria-label="Compile PPTX deck"
            className="rounded-md bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {submitting ? "Compiling..." : "Compile Deck"}
          </button>
        </div>
      </form>

      <form
        onSubmit={(e) => void handleLookupJob(e)}
        aria-label="Lookup PPTX job by ID"
        className="mb-4 flex flex-wrap gap-2"
      >
        <input
          type="text"
          value={lookupId}
          onChange={(e) => setLookupId(e.target.value)}
          placeholder="Load existing job ID (e.g. f02_...)"
          aria-label="Job ID to load"
          className="min-w-[220px] flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
        />
        <button
          type="submit"
          disabled={!lookupId.trim() || busyId === lookupId.trim()}
          aria-label="Load PPTX job by ID"
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Load Job
        </button>
      </form>

      {error && (
        <div
          role="alert"
          className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-800"
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800"
        >
          {notice}
        </div>
      )}

      {jobs.length === 0 ? (
        <div
          role="status"
          className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-600"
        >
          No PPTX compilation jobs loaded in this session. Compile a deck or load one by job ID.
        </div>
      ) : (
        <ul className="space-y-3" aria-label="Compiled PPTX jobs">
          {jobs.map((job) => {
            const isBusy = busyId === job.resource_id;
            return (
              <li
                key={job.resource_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3.5"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-slate-900">{job.spec.title}</p>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                      v{job.version}
                    </span>
                    <span
                      className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                        job.degraded_fallback_used
                          ? "bg-amber-100 text-amber-900"
                          : "bg-emerald-100 text-emerald-900"
                      }`}
                    >
                      {job.status}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-slate-500">
                    {job.resource_id} · {job.blueprint.slide_count} slides ·{" "}
                    {job.blueprint.tokens_estimated} est. tokens · HMAC{" "}
                    {job.audit_checksum.slice(0, 12)}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handlePatchJob(job)}
                    aria-label={`Revise ${job.spec.title}`}
                    className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                  >
                    Revise (PATCH)
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleStreamArtifact(job)}
                    aria-label={`Inspect stream event for ${job.spec.title}`}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Stream Event
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDeleteJob(job)}
                    aria-label={`Delete ${job.spec.title}`}
                    className="rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {streamPreview && (
        <div
          aria-label="PPTX SSE stream event preview"
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3"
        >
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-xs font-semibold text-slate-700">
              SSE Blueprint Event ({streamPreview.jobId})
            </h3>
            <button
              type="button"
              onClick={() => setStreamPreview(null)}
              aria-label="Close SSE event preview"
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              Close
            </button>
          </div>
          <pre className="max-h-40 overflow-auto rounded bg-white p-2 font-mono text-[11px] text-slate-700">
            {streamPreview.payload}
          </pre>
        </div>
      )}
    </section>
  );
}

export default PromptToPptxEnginePanel;
