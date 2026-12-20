"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";

export type DiagramType =
  | "flowchart"
  | "architecture"
  | "sequence"
  | "org_chart"
  | "illustration";

export interface GroundedSourceSpan {
  source_id: string;
  label: string;
  excerpt: string;
  start_offset: number;
  end_offset: number;
  confidence: number;
  verified: boolean;
  matched_node_ids: string[];
  span_hash: string;
}

export interface DiagramAstNode {
  id: string;
  label: string;
  kind: string;
}

export interface DiagramAstEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
}

export interface DiagramAst {
  diagram_type: DiagramType;
  mode: string;
  nodes: DiagramAstNode[];
  edges: DiagramAstEdge[];
  palette: string[];
}

export interface DiagramRecord {
  id: string;
  tenant_id: string;
  status: string;
  version: number;
  diagram_type: DiagramType;
  prompt: string;
  brand_colors: string[];
  svg_markup: string;
  diagram_ast: DiagramAst;
  confidence_score: number;
  grounded_spans: GroundedSourceSpan[];
  degraded_fallback_used: boolean;
  latency_ms: number;
  units_consumed: number;
  audit_checksum: string;
  created_at: string;
  updated_at: string;
}

export interface DiagramUsageQuota {
  tenant_id: string;
  total_units_consumed: number;
  ledger_entries: number;
  quota_limit?: number;
}

export type PanelState = "loading" | "empty" | "error" | "active" | "degraded";

export interface CustomDiagramGenPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

interface ListDiagramsResponse {
  tenant_id?: string;
  count?: number;
  items?: DiagramRecord[];
}

const ENDPOINT_SLUG = "/api/v2/rj_gamma/r17-custom-illustration-diagram-gen";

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
    headers["Idempotency-Key"] = `r30-f04-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  }
  return headers;
}

function clampConfidence(score: number): number {
  if (!Number.isFinite(score)) {
    return 0;
  }
  return Math.max(0, Math.min(1, score));
}

export function CustomDiagramGenPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: CustomDiagramGenPanelProps): React.ReactElement {
  const [diagrams, setDiagrams] = useState<DiagramRecord[]>([]);
  const [usage, setUsage] = useState<DiagramUsageQuota | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [svgArtifact, setSvgArtifact] = useState<{ diagramId: string; svg: string } | null>(null);

  // Create form state matching DiagramCreateRequest
  const [prompt, setPrompt] = useState<string>("");
  const [diagramType, setDiagramType] = useState<DiagramType>("architecture");
  const [primaryColorInput, setPrimaryColorInput] = useState<string>("#1D4ED8");

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [listRes, usageRes] = await Promise.all([
        fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
          method: "GET",
          headers: buildHeaders(authToken, apiKey),
        }),
        fetch(`${baseUrl}${ENDPOINT_SLUG}/usage`, {
          method: "GET",
          headers: buildHeaders(authToken, apiKey),
        }),
      ]);

      if (!listRes.ok) {
        const body = (await listRes.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to load diagrams (HTTP ${listRes.status})`);
      }

      const listData = (await listRes.json()) as ListDiagramsResponse;
      const items = Array.isArray(listData.items) ? listData.items : [];
      setDiagrams(items);
      setSelectedId((prev) =>
        prev && items.some((d) => d.id === prev) ? prev : (items[0]?.id ?? null),
      );

      if (usageRes.ok) {
        setUsage((await usageRes.json()) as DiagramUsageQuota);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load diagrams");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, baseUrl]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const activeDiagram = useMemo<DiagramRecord | null>(() => {
    if (diagrams.length === 0) {
      return null;
    }
    return diagrams.find((item) => item.id === selectedId) ?? diagrams[0];
  }, [diagrams, selectedId]);

  const resolvedState: PanelState = useMemo(() => {
    if (loading && diagrams.length === 0) {
      return "loading";
    }
    if (error && diagrams.length === 0) {
      return "error";
    }
    if (!activeDiagram) {
      return "empty";
    }
    if (activeDiagram.degraded_fallback_used || activeDiagram.status === "degraded") {
      return "degraded";
    }
    return "active";
  }, [activeDiagram, diagrams.length, error, loading]);

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedPrompt = prompt.trim();
    if (trimmedPrompt.length < 3) {
      setError("Prompt must be at least 3 characters.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "POST",
        headers: buildHeaders(authToken, apiKey, true),
        body: JSON.stringify({
          prompt: trimmedPrompt,
          diagram_type: diagramType,
          brand_colors: [primaryColorInput.trim().toUpperCase(), "#0F172A", "#F8FAFC"],
          source_spans: [],
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to generate diagram (HTTP ${res.status})`);
      }
      const created = (await res.json()) as DiagramRecord;
      setPrompt("");
      setSelectedId(created.id);
      setNotice(`Generated ${created.diagram_type} diagram (v${created.version}).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate diagram");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRegenerate = async (diagram: DiagramRecord) => {
    setBusyId(diagram.id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${diagram.id}`, {
        method: "PATCH",
        headers: buildHeaders(authToken, apiKey),
        body: JSON.stringify({
          expected_version: diagram.version,
          prompt: `${diagram.prompt} (refined v${diagram.version + 1})`.slice(0, 4000),
          diagram_type: diagram.diagram_type,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to update diagram (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as DiagramRecord;
      setNotice(`Regenerated diagram ${updated.id} to v${updated.version}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update diagram");
    } finally {
      setBusyId(null);
    }
  };

  const handleInspectSvgArtifact = async (diagram: DiagramRecord) => {
    setBusyId(diagram.id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${diagram.id}`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to fetch SVG artifact (HTTP ${res.status})`);
      }
      const fetched = (await res.json()) as DiagramRecord;
      setSvgArtifact({ diagramId: fetched.id, svg: fetched.svg_markup });
      setNotice(`Loaded SVG markup artifact for ${fetched.id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load SVG artifact");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (diagram: DiagramRecord) => {
    setBusyId(diagram.id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${diagram.id}`, {
        method: "DELETE",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to delete diagram (HTTP ${res.status})`);
      }
      if (svgArtifact?.diagramId === diagram.id) {
        setSvgArtifact(null);
      }
      setNotice(`Deleted diagram ${diagram.id} (immutable usage ledger preserved).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete diagram");
    } finally {
      setBusyId(null);
    }
  };

  const confidencePercent = activeDiagram
    ? Math.round(clampConfidence(activeDiagram.confidence_score) * 100)
    : 0;
  const primaryColor = activeDiagram?.brand_colors[0] ?? "#1D4ED8";
  const inkColor = activeDiagram?.brand_colors[1] ?? "#0F172A";
  const surfaceColor = activeDiagram?.brand_colors[2] ?? "#F8FAFC";

  return (
    <section
      role="region"
      aria-label="Custom Illustration and Diagram Generator"
      aria-busy={loading || submitting}
      className="rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-sm"
    >
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            Custom Illustration &amp; Diagram Generator (R30-F04)
          </h2>
          <p className="text-xs text-slate-500">
            Grounded SVG/AST synthesis with calibrated confidence and immutable quota tracking.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {usage && (
            <div
              role="status"
              aria-label="Immutable tenant usage quota"
              className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-right"
            >
              <div className="text-[11px] font-medium text-slate-500">Usage Quota</div>
              <div className="text-xs font-semibold text-slate-900">
                {usage.total_units_consumed}
                {typeof usage.quota_limit === "number" ? ` / ${usage.quota_limit}` : ""} units ·{" "}
                {usage.ledger_entries} entries
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            aria-label="Refresh diagrams"
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </header>

      <form
        onSubmit={(e) => void handleCreate(e)}
        aria-label="Generate custom diagram"
        className="mb-5 grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 sm:col-span-2">
          Prompt
          <input
            type="text"
            required
            minLength={3}
            maxLength={4000}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Client gateway -> FastAPI -> Postgres"
            aria-label="Diagram prompt"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Diagram Type
          <select
            value={diagramType}
            onChange={(e) => setDiagramType(e.target.value as DiagramType)}
            aria-label="Diagram type"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          >
            <option value="architecture">architecture</option>
            <option value="flowchart">flowchart</option>
            <option value="sequence">sequence</option>
            <option value="org_chart">org_chart</option>
            <option value="illustration">illustration</option>
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Brand Color Hex
          <input
            type="text"
            required
            pattern="^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$"
            value={primaryColorInput}
            onChange={(e) => setPrimaryColorInput(e.target.value)}
            aria-label="Primary brand color hex"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm text-slate-900"
          />
        </label>

        <div className="sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            disabled={submitting}
            aria-label="Generate diagram"
            className="rounded-md bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {submitting ? "Generating..." : "Generate Diagram"}
          </button>
        </div>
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

      {resolvedState === "loading" && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-lg border border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-600"
        >
          Loading diagrams and source-span grounding metadata...
        </div>
      )}

      {resolvedState === "empty" && (
        <div
          role="status"
          className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-600"
        >
          No custom illustrations or diagrams have been generated for this workspace yet.
        </div>
      )}

      {(resolvedState === "active" || resolvedState === "degraded") && activeDiagram && (
        <div className="space-y-4">
          {resolvedState === "degraded" && (
            <div
              role="status"
              aria-live="polite"
              className="rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900"
            >
              <strong>Degraded fallback active:</strong> Tenant is running in deterministic
              low-latency fallback mode ({activeDiagram.latency_ms.toFixed(1)} ms).
            </div>
          )}

          {diagrams.length > 0 && (
            <nav aria-label="Generated diagrams" className="flex flex-wrap gap-2">
              {diagrams.map((item) => {
                const isSelected = item.id === activeDiagram.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={isSelected}
                    onClick={() => setSelectedId(item.id)}
                    className={
                      isSelected
                        ? "rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
                        : "rounded-md border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    }
                  >
                    {item.diagram_type} · v{item.version}
                  </button>
                );
              })}
            </nav>
          )}

          <article
            aria-label={`Diagram ${activeDiagram.id}`}
            className="space-y-4 rounded-lg border border-slate-200 p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <span className="inline-block rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-slate-700">
                  {activeDiagram.diagram_type}
                </span>
                <span className="ml-2 text-xs text-slate-500">
                  {activeDiagram.id} · v{activeDiagram.version} ·{" "}
                  {activeDiagram.latency_ms.toFixed(1)} ms · {activeDiagram.units_consumed} units
                </span>
                <p className="mt-1 text-sm font-medium text-slate-900">{activeDiagram.prompt}</p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busyId === activeDiagram.id}
                  onClick={() => void handleRegenerate(activeDiagram)}
                  aria-label={`Regenerate diagram ${activeDiagram.id}`}
                  className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                >
                  Regenerate (PATCH)
                </button>
                <button
                  type="button"
                  disabled={busyId === activeDiagram.id}
                  onClick={() => void handleInspectSvgArtifact(activeDiagram)}
                  aria-label={`Inspect SVG markup for ${activeDiagram.id}`}
                  className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  SVG Markup
                </button>
                <button
                  type="button"
                  disabled={busyId === activeDiagram.id}
                  onClick={() => void handleDelete(activeDiagram)}
                  aria-label={`Delete diagram ${activeDiagram.id}`}
                  className="rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                >
                  Delete
                </button>
              </div>
            </div>

            <div className="min-w-[160px] max-w-xs">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-slate-600">Confidence</span>
                <span className="font-semibold text-slate-900">{confidencePercent}%</span>
              </div>
              <div
                role="meter"
                aria-label="Calibrated confidence score"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={confidencePercent}
                className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-200"
              >
                <div
                  className="h-full rounded-full transition-all"
                  style={{ width: `${confidencePercent}%`, backgroundColor: primaryColor }}
                />
              </div>
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 p-3">
              <svg
                role="img"
                aria-label={`${activeDiagram.diagram_type} visual preview for ${activeDiagram.prompt}`}
                viewBox={`0 0 ${Math.max(480, activeDiagram.diagram_ast.nodes.length * 180 + 60)} 180`}
                className="h-44 w-full min-w-[460px]"
              >
                <rect
                  x={0}
                  y={0}
                  width={Math.max(480, activeDiagram.diagram_ast.nodes.length * 180 + 60)}
                  height={180}
                  rx={10}
                  fill={surfaceColor}
                />
                {activeDiagram.diagram_ast.edges.map((edge) => {
                  const srcIdx = activeDiagram.diagram_ast.nodes.findIndex(
                    (n) => n.id === edge.source,
                  );
                  const dstIdx = activeDiagram.diagram_ast.nodes.findIndex(
                    (n) => n.id === edge.target,
                  );
                  if (srcIdx < 0 || dstIdx < 0) {
                    return null;
                  }
                  return (
                    <line
                      key={edge.id}
                      x1={30 + srcIdx * 175 + 145}
                      y1={90}
                      x2={30 + dstIdx * 175}
                      y2={90}
                      stroke={primaryColor}
                      strokeWidth={2}
                    />
                  );
                })}
                {activeDiagram.diagram_ast.nodes.map((node, idx) => {
                  const x = 30 + idx * 175;
                  return (
                    <g key={node.id}>
                      <rect
                        x={x}
                        y={54}
                        width={145}
                        height={72}
                        rx={8}
                        fill="#FFFFFF"
                        stroke={primaryColor}
                        strokeWidth={2}
                      />
                      <text
                        x={x + 72}
                        y={94}
                        textAnchor="middle"
                        fontSize={12}
                        fontFamily="sans-serif"
                        fill={inkColor}
                      >
                        {node.label.slice(0, 24)}
                      </text>
                    </g>
                  );
                })}
              </svg>
            </div>

            {svgArtifact && svgArtifact.diagramId === activeDiagram.id && (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="mb-1 flex items-center justify-between">
                  <h3 className="text-xs font-semibold text-slate-700">SVG Markup Artifact</h3>
                  <button
                    type="button"
                    onClick={() => setSvgArtifact(null)}
                    aria-label="Close SVG markup preview"
                    className="text-xs text-slate-500 hover:text-slate-800"
                  >
                    Close
                  </button>
                </div>
                <pre className="max-h-40 overflow-auto rounded bg-white p-2 font-mono text-[11px] text-slate-700">
                  {svgArtifact.svg}
                </pre>
              </div>
            )}

            <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500">
              <span>Checksum: {activeDiagram.audit_checksum.slice(0, 16)}</span>
              <span>Palette: {activeDiagram.brand_colors.join(", ")}</span>
            </footer>
          </article>
        </div>
      )}
    </section>
  );
}

export default CustomDiagramGenPanel;
