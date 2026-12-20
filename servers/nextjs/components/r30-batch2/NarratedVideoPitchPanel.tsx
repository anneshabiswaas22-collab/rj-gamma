"use client";

import React, { useCallback, useEffect, useId, useState } from "react";

export interface NarratedVideoPitchSegment {
  id: string;
  export_id: string;
  segment_index: number;
  title: string;
  script_text: string;
  duration_ms: number;
  tags: string[];
  rrf_score: number;
  checksum: string;
  created_at: string;
}

export interface NarratedVideoPitchQueryPlan {
  strategy: string;
  pushdown_applied: boolean;
  predicate_order: string[];
  estimated_cost: number;
  candidate_count: number;
  filtered_count: number;
  selected_count: number;
  prefilter_bitmap_hex: string;
  rrf_k: number;
  degraded_mode: boolean;
}

export interface NarratedVideoPitchExport {
  schema_version: string;
  feature_id: string;
  export_id: string;
  tenant_id: string;
  idempotency_key: string;
  status: "QUEUED" | "RENDERING" | "READY" | "PUBLISHED" | "FAILED" | "DEGRADED_FALLBACK";
  version: number;
  audit_checksum: string;
  deck_id: string;
  pitch_title: string;
  voice_profile: string;
  resolution: "720p" | "1080p" | "4k";
  fps: 24 | 30 | 60;
  degraded_fallback_used: boolean;
  total_duration_ms: number;
  estimated_render_seconds: number;
  query_plan: NarratedVideoPitchQueryPlan;
  segments: NarratedVideoPitchSegment[];
  server_latency_ms: number;
  created_at: string;
  updated_at: string;
}

export interface NarratedVideoPitchPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
  initialExports?: NarratedVideoPitchExport[];
  onExportSelected?: (item: NarratedVideoPitchExport) => void;
  onExportDeleted?: (exportId: string) => void;
}

const DEFAULT_API_BASE = "/api/v2/rj_gamma/r02-narrated-async-video-pitch-export";

const STATUS_BADGE_CLASSES: Record<NarratedVideoPitchExport["status"], string> = {
  QUEUED: "bg-slate-100 text-slate-800 border-slate-300",
  RENDERING: "bg-blue-100 text-blue-800 border-blue-300",
  READY: "bg-emerald-100 text-emerald-800 border-emerald-300",
  PUBLISHED: "bg-indigo-100 text-indigo-800 border-indigo-300",
  FAILED: "bg-red-100 text-red-800 border-red-300",
  DEGRADED_FALLBACK: "bg-amber-100 text-amber-900 border-amber-300",
};

function formatDurationMs(durationMs: number): string {
  const totalSeconds = Math.max(0, Math.round(durationMs / 1000));
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function NarratedVideoPitchPanel({
  apiBaseUrl = DEFAULT_API_BASE,
  authToken,
  apiKey,
  initialExports = [],
  onExportSelected,
  onExportDeleted,
}: NarratedVideoPitchPanelProps): React.ReactElement {
  const headingId = useId();
  const titleInputId = useId();
  const deckInputId = useId();
  const voiceSelectId = useId();
  const resolutionSelectId = useId();
  const tagsInputId = useId();
  const scriptInputId = useId();

  const [exportsList, setExportsList] = useState<NarratedVideoPitchExport[]>(initialExports);
  const [selectedExport, setSelectedExport] = useState<NarratedVideoPitchExport | null>(
    initialExports[0] ?? null
  );
  const [pitchTitle, setPitchTitle] = useState("Q4 Executive Investor Pitch");
  const [deckId, setDeckId] = useState("deck-exec-001");
  const [voiceProfile, setVoiceProfile] = useState("studio_neutral");
  const [resolution, setResolution] = useState<"720p" | "1080p" | "4k">("1080p");
  const [requiredTagsInput, setRequiredTagsInput] = useState("executive");
  const [scriptText, setScriptText] = useState(
    "Welcome to our quarterly product walkthrough highlighting revenue momentum and customer retention."
  );
  const [isLoading, setIsLoading] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [streamEvents, setStreamEvents] = useState<string[]>([]);

  const buildHeaders = useCallback(
    (extra?: Record<string, string>): Record<string, string> => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(extra ?? {}),
      };
      if (authToken) {
        headers.Authorization = `Bearer ${authToken}`;
    if (apiKey) { headers["X-API-Key"] = apiKey; }
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const fetchExports = useCallback(async () => {
    setIsLoading(true);
    setErrorMessage(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: "GET",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errBody.message || `Failed to load exports (HTTP ${res.status})`);
      }
      const data = (await res.json()) as { items?: NarratedVideoPitchExport[] };
      const items = data.items ?? [];
      setExportsList(items);
      setSelectedExport((prev) => {
        if (!prev) return items[0] ?? null;
        return items.find((item) => item.export_id === prev.export_id) ?? items[0] ?? null;
      });
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Unable to load narrated exports.");
    } finally {
      setIsLoading(false);
    }
  }, [apiBaseUrl, buildHeaders]);

  useEffect(() => {
    if (initialExports.length === 0) {
      void fetchExports();
    }
  }, [fetchExports, initialExports.length]);

  const handleSelectExport = (item: NarratedVideoPitchExport) => {
    setSelectedExport(item);
    setStreamEvents([]);
    onExportSelected?.(item);
  };

  const handleCreateExport = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setIsSubmitting(true);
    setErrorMessage(null);
    setStatusMessage(null);

    const parsedTags = requiredTagsInput
      .split(",")
      .map((t) => t.trim().toLowerCase())
      .filter(Boolean);

    const idempotencyKey = `ui-f06-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

    try {
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": idempotencyKey }),
        credentials: "include",
        body: JSON.stringify({
          deck_id: deckId.trim(),
          pitch_title: pitchTitle.trim(),
          voice_profile: voiceProfile,
          resolution,
          fps: 30,
          rrf_k: 60,
          max_segments: 12,
          predicates: {
            required_tags: parsedTags,
          },
          segments: [
            {
              title: "Opening Hook",
              script_text: scriptText.trim(),
              duration_ms: 18000,
              tags: parsedTags.length > 0 ? parsedTags : ["executive"],
              semantic_score: 0.94,
              lexical_score: 0.88,
              engagement_weight: 0.91,
            },
          ],
          target_status: "READY",
        }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errBody.message || `Export creation failed (HTTP ${res.status})`);
      }
      const created = (await res.json()) as NarratedVideoPitchExport;
      setExportsList((prev) => [created, ...prev.filter((x) => x.export_id !== created.export_id)]);
      setSelectedExport(created);
      setStatusMessage(`Created narrated export "${created.pitch_title}" (${created.status}).`);
      onExportSelected?.(created);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to create narrated export.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handlePublishSelected = async () => {
    if (!selectedExport) return;
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${encodeURIComponent(selectedExport.export_id)}`, {
        method: "PATCH",
        headers: buildHeaders(),
        credentials: "include",
        body: JSON.stringify({
          expected_version: selectedExport.version,
          status: "PUBLISHED",
          reason: "Published from NarratedVideoPitchPanel",
        }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errBody.message || `Publish failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as NarratedVideoPitchExport;
      setExportsList((prev) =>
        prev.map((item) => (item.export_id === updated.export_id ? updated : item))
      );
      setSelectedExport(updated);
      setStatusMessage(`Published "${updated.pitch_title}" (v${updated.version}).`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to publish export.");
    }
  };

  const handleInspectStream = async () => {
    if (!selectedExport) return;
    setErrorMessage(null);
    try {
      const res = await fetch(
        `${apiBaseUrl}/${encodeURIComponent(selectedExport.export_id)}/stream`,
        {
          method: "GET",
          headers: buildHeaders(),
          credentials: "include",
        }
      );
      if (!res.ok) {
        throw new Error(`Stream request failed (HTTP ${res.status})`);
      }
      const rawText = await res.text();
      const lines = rawText
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim());
      setStreamEvents(lines);
      setStatusMessage(`Loaded ${lines.length} CloudEvents from SSE stream.`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to read SSE stream.");
    }
  };

  const handleDeleteSelected = async () => {
    if (!selectedExport) return;
    const targetId = selectedExport.export_id;
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${encodeURIComponent(targetId)}`, {
        method: "DELETE",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errBody.message || `Delete failed (HTTP ${res.status})`);
      }
      const remaining = exportsList.filter((item) => item.export_id !== targetId);
      setExportsList(remaining);
      setSelectedExport(remaining[0] ?? null);
      setStreamEvents([]);
      setStatusMessage(`Deleted narrated export ${targetId} and its segments.`);
      onExportDeleted?.(targetId);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to delete export.");
    }
  };

  return (
    <section
      aria-labelledby={headingId}
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h2 id={headingId} className="text-lg font-semibold text-slate-900">
            Narrated Async Video Pitch Export
          </h2>
          <p className="text-sm text-slate-600">
            R22 bitmap pre-filter intersection and Reciprocal Rank Fusion (RRF) segment planner.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void fetchExports()}
          disabled={isLoading}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50"
        >
          {isLoading ? "Refreshing..." : "Refresh Exports"}
        </button>
      </div>

      {errorMessage ? (
        <div
          role="alert"
          className="mt-4 rounded-md border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-800"
        >
          {errorMessage}
        </div>
      ) : null}

      {statusMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900"
        >
          {statusMessage}
        </div>
      ) : null}

      <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
        <form
          onSubmit={(e) => void handleCreateExport(e)}
          aria-label="Create narrated video pitch export"
          className="space-y-4 rounded-lg border border-slate-200 bg-slate-50 p-4 lg:col-span-5"
        >
          <h3 className="text-sm font-semibold text-slate-900">New Video Pitch Export</h3>

          <div>
            <label htmlFor={titleInputId} className="block text-xs font-medium text-slate-700">
              Pitch Title
            </label>
            <input
              id={titleInputId}
              type="text"
              required
              value={pitchTitle}
              onChange={(e) => setPitchTitle(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor={deckInputId} className="block text-xs font-medium text-slate-700">
                Deck ID
              </label>
              <input
                id={deckInputId}
                type="text"
                required
                value={deckId}
                onChange={(e) => setDeckId(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>
            <div>
              <label
                htmlFor={resolutionSelectId}
                className="block text-xs font-medium text-slate-700"
              >
                Resolution
              </label>
              <select
                id={resolutionSelectId}
                value={resolution}
                onChange={(e) => setResolution(e.target.value as "720p" | "1080p" | "4k")}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              >
                <option value="720p">720p HD</option>
                <option value="1080p">1080p Full HD</option>
                <option value="4k">4K UHD</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor={voiceSelectId} className="block text-xs font-medium text-slate-700">
                Voice Profile
              </label>
              <select
                id={voiceSelectId}
                value={voiceProfile}
                onChange={(e) => setVoiceProfile(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              >
                <option value="studio_neutral">Studio Neutral</option>
                <option value="executive_warm">Executive Warm</option>
                <option value="product_crisp">Product Crisp</option>
              </select>
            </div>
            <div>
              <label htmlFor={tagsInputId} className="block text-xs font-medium text-slate-700">
                Required Tags (comma-separated)
              </label>
              <input
                id={tagsInputId}
                type="text"
                value={requiredTagsInput}
                onChange={(e) => setRequiredTagsInput(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>
          </div>

          <div>
            <label htmlFor={scriptInputId} className="block text-xs font-medium text-slate-700">
              Opening Narration Script
            </label>
            <textarea
              id={scriptInputId}
              rows={3}
              required
              value={scriptText}
              onChange={(e) => setScriptText(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
            />
          </div>

          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full rounded-md bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50"
          >
            {isSubmitting ? "Planning & Exporting..." : "Create Narrated Export"}
          </button>
        </form>

        <div className="space-y-4 lg:col-span-7">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Tenant Exports ({exportsList.length})
            </h3>
            {exportsList.length === 0 ? (
              <p className="mt-2 text-sm text-slate-500">
                No narrated video pitch exports found yet.
              </p>
            ) : (
              <ul className="mt-2 space-y-2" aria-label="Narrated video pitch exports list">
                {exportsList.map((item) => {
                  const isSelected = selectedExport?.export_id === item.export_id;
                  return (
                    <li key={item.export_id}>
                      <button
                        type="button"
                        onClick={() => handleSelectExport(item)}
                        aria-pressed={isSelected}
                        className={`flex w-full items-center justify-between rounded-lg border px-3 py-2.5 text-left transition ${
                          isSelected
                            ? "border-indigo-500 bg-indigo-50/60"
                            : "border-slate-200 bg-white hover:bg-slate-50"
                        }`}
                      >
                        <div>
                          <div className="text-sm font-medium text-slate-900">
                            {item.pitch_title}
                          </div>
                          <div className="text-xs text-slate-500">
                            {item.resolution} • {item.segments.length} segments •{" "}
                            {formatDurationMs(item.total_duration_ms)} • v{item.version}
                          </div>
                        </div>
                        <span
                          className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                            STATUS_BADGE_CLASSES[item.status]
                          }`}
                        >
                          {item.status}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {selectedExport ? (
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="text-sm font-semibold text-slate-900">
                    {selectedExport.pitch_title}
                  </h4>
                  <p className="text-xs text-slate-500">
                    Strategy: {selectedExport.query_plan.strategy} • Bitmap:{" "}
                    <code>{selectedExport.query_plan.prefilter_bitmap_hex}</code> • HMAC:{" "}
                    <code>{selectedExport.audit_checksum.slice(0, 12)}...</code>
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => void handlePublishSelected()}
                    className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  >
                    Publish (v{selectedExport.version})
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleInspectStream()}
                    className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  >
                    Stream Events
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteSelected()}
                    className="rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50 focus:outline-none focus:ring-2 focus:ring-red-500"
                  >
                    Delete
                  </button>
                </div>
              </div>

              <ol className="mt-4 space-y-2" aria-label="Ordered narrated segments">
                {selectedExport.segments.map((seg) => (
                  <li
                    key={seg.id}
                    className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>
                        #{seg.segment_index + 1} {seg.title}
                      </span>
                      <span className="text-slate-600">
                        RRF {seg.rrf_score.toFixed(4)} • {formatDurationMs(seg.duration_ms)}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-700">{seg.script_text}</p>
                    {seg.tags.length > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {seg.tags.map((tag) => (
                          <span
                            key={tag}
                            className="rounded bg-slate-200 px-1.5 py-0.5 text-[11px] text-slate-700"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </li>
                ))}
              </ol>

              {streamEvents.length > 0 ? (
                <div className="mt-4 rounded-md border border-slate-200 bg-slate-900 p-3 text-xs text-slate-100">
                  <div className="mb-1 font-semibold text-slate-300">
                    SSE CloudEvents ({streamEvents.length})
                  </div>
                  <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all">
                    {streamEvents.join("\n")}
                  </pre>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}

export default NarratedVideoPitchPanel;
