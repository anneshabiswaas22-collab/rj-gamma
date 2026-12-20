"use client";

import React, { useCallback, useState } from "react";

export interface OnboardingImporterPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

type SourceFormat = "markdown" | "pptx_outline" | "notion_blocks";

interface LcpBudget {
  budget_ms: number;
  estimated_lcp_ms: number;
  eager_estimate_ms: number;
  headroom_ms: number;
  within_budget: boolean;
  hydration_strategy: string;
  score: number;
}

interface ImportedTemplate {
  id: string;
  template_slug: string;
  slide_count: number;
  quality_score: number;
  structure: {
    family: string;
    source_format: string;
    hydration_strategy: string;
    slides: Array<{
      slide_index: number;
      title: string;
      layout: string;
      bullets: string[];
      interactive_widget: string | null;
      hydration_priority: string;
    }>;
  };
}

interface OnboardingProgress {
  resource_id: string;
  progress_id: string;
  deck_title: string;
  status: string;
  version: number;
  current_stage: string;
  next_stage: string | null;
  allowed_stages: string[];
  source_format: SourceFormat;
  lcp_budget: LcpBudget;
  templates: ImportedTemplate[];
  checksum_valid: boolean;
}

const DEFAULT_MARKDOWN = `# Executive Onboarding Deck
- Zero-friction importer for Markdown, PPTX outlines, and Notion blocks
- Interactive poll and KPI templates hydrated under 1200ms LCP

## Revenue Metrics & Growth
- ARR grew 42% YoY with 118% net dollar retention
- Interactive metric filter ready for board review

## Q4 Rollout Timeline
- Phase 1: Upload and analyze source structure
- Phase 2: Map to brand-locked interactive templates`;

const STAGES = ["UPLOAD", "ANALYZED", "TEMPLATE_MAPPED", "INTERACTIVE_READY"];

export function OnboardingImporterPanel({
  apiBaseUrl = "/api/v2/rj_gamma/zero-friction-importer-interactive-templates",
  authToken,
  apiKey,
}: OnboardingImporterPanelProps) {
  const [deckTitle, setDeckTitle] = useState("Executive Onboarding Deck");
  const [sourceFormat, setSourceFormat] = useState<SourceFormat>("markdown");
  const [templateFamily, setTemplateFamily] = useState("executive-interactive");
  const [rawContent, setRawContent] = useState(DEFAULT_MARKDOWN);
  const [progress, setProgress] = useState<OnboardingProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f19-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const handleCreateImport = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          deck_title: deckTitle,
          source_format: sourceFormat,
          target_template_family: templateFamily,
          raw_content: rawContent,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Import failed (${res.status})`);
      } else {
        setProgress(body);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleAdvance = async () => {
    if (!progress || !progress.next_stage) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${progress.progress_id}/advance`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: progress.version,
          target_stage: progress.next_stage,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Advance failed (${res.status})`);
      } else {
        setProgress(body);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!progress) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${progress.progress_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Delete failed (${res.status})`);
      } else {
        setProgress(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const activeStageIndex = progress ? STAGES.indexOf(progress.current_stage) : -1;

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            Zero-Friction Importer &amp; Interactive Templates
          </h2>
          <p className="text-sm text-slate-600">
            Normalize Markdown, PPTX outlines, or Notion blocks with LCP &lt; 1200ms hydration scoring.
          </p>
        </div>
        {progress && (
          <span
            className={`rounded-full px-3 py-1 text-xs font-medium ${
              progress.lcp_budget.within_budget
                ? "bg-emerald-50 text-emerald-700"
                : "bg-amber-50 text-amber-700"
            }`}
          >
            LCP {progress.lcp_budget.estimated_lcp_ms}ms / {progress.lcp_budget.budget_ms}ms
          </span>
        )}
      </div>

      <div className="mb-5 grid grid-cols-4 gap-2">
        {STAGES.map((stage, idx) => {
          const completed = idx <= activeStageIndex;
          return (
            <div
              key={stage}
              className={`rounded border px-3 py-2 text-center text-xs font-medium ${
                completed
                  ? "border-indigo-500 bg-indigo-50 text-indigo-800"
                  : "border-slate-200 bg-slate-50 text-slate-500"
              }`}
            >
              {idx + 1}. {stage}
            </div>
          );
        })}
      </div>

      <form onSubmit={handleCreateImport} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <label className="block text-xs font-medium text-slate-700">
            Deck Title
            <input
              type="text"
              value={deckTitle}
              onChange={(e) => setDeckTitle(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
              required
            />
          </label>
          <label className="block text-xs font-medium text-slate-700">
            Source Format
            <select
              value={sourceFormat}
              onChange={(e) => setSourceFormat(e.target.value as SourceFormat)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            >
              <option value="markdown">Markdown</option>
              <option value="pptx_outline">PPTX Outline</option>
              <option value="notion_blocks">Notion Blocks</option>
            </select>
          </label>
          <label className="block text-xs font-medium text-slate-700">
            Template Family
            <input
              type="text"
              value={templateFamily}
              onChange={(e) => setTemplateFamily(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
              required
            />
          </label>
        </div>

        <label className="block text-xs font-medium text-slate-700">
          Source Content
          <textarea
            value={rawContent}
            onChange={(e) => setRawContent(e.target.value)}
            rows={6}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 font-mono text-xs"
            required
          />
        </label>

        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Processing..." : "Import Content"}
          </button>
          {progress && progress.next_stage && (
            <button
              type="button"
              onClick={handleAdvance}
              disabled={loading}
              className="rounded bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              Advance to {progress.next_stage}
            </button>
          )}
          {progress && (
            <button
              type="button"
              onClick={handleDelete}
              disabled={loading}
              className="rounded border border-rose-300 px-4 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
            >
              Delete
            </button>
          )}
        </div>
      </form>

      {error && (
        <div className="mt-4 rounded border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {progress && (
        <div className="mt-6 space-y-4 border-t border-slate-200 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>
              ID: <code className="font-mono">{progress.progress_id}</code> (v{progress.version})
            </span>
            <span>
              Strategy: <strong>{progress.lcp_budget.hydration_strategy}</strong> | Audit:{" "}
              {progress.checksum_valid ? "Valid" : "Mismatch"}
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50">
                <tr>
                  <th className="px-3 py-2 font-medium text-slate-600">Template Slug</th>
                  <th className="px-3 py-2 font-medium text-slate-600">Slides</th>
                  <th className="px-3 py-2 font-medium text-slate-600">Quality</th>
                  <th className="px-3 py-2 font-medium text-slate-600">Strategy</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {progress.templates.map((tpl) => (
                  <tr key={tpl.id}>
                    <td className="px-3 py-2 font-mono text-slate-800">{tpl.template_slug}</td>
                    <td className="px-3 py-2">{tpl.slide_count}</td>
                    <td className="px-3 py-2">{tpl.quality_score}</td>
                    <td className="px-3 py-2">{tpl.structure.hydration_strategy}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
