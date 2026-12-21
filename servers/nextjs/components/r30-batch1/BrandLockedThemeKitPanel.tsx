"use client";

import React, { useCallback, useEffect, useState } from "react";

export type BrandKitStatus =
  | "DRAFT"
  | "VALIDATED"
  | "COMPILED"
  | "LOCKED"
  | "FAILED"
  | "DEGRADED_FALLBACK";

export type ColorTokenRole =
  | "primary"
  | "secondary"
  | "background"
  | "surface"
  | "text_primary"
  | "text_secondary"
  | "accent"
  | "danger";

export interface BrandColorToken {
  name: string;
  hex_value: string;
  role: ColorTokenRole;
  locked: boolean;
}

export interface BrandKitSpec {
  kit_name: string;
  brand_id: string;
  palette: BrandColorToken[];
  heading_font: string;
  body_font: string;
  wcag_level: "AA" | "AAA";
  assets?: Array<{
    asset_id: string;
    asset_url: string;
    zone: "top_left" | "top_right" | "bottom_left" | "bottom_right" | "header" | "footer";
    locked: boolean;
  }>;
  deck_ast?: Array<{
    node_id: string;
    node_type: "deck" | "slide" | "text" | "media" | "chart";
    children: string[];
    color_token?: string | null;
    background_token?: string | null;
  }>;
}

export interface BrandKitRecord {
  schema_version?: string;
  feature_id?: string;
  resource_id: string;
  tenant_id?: string;
  status: BrandKitStatus | string;
  version: number;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  server_latency_ms?: number;
  spec: BrandKitSpec;
  manifest?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
}

export interface BrandLockedThemeKitPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

interface ListKitsResponse {
  items?: BrandKitRecord[];
  count?: number;
  tenant_id?: string;
}

const ENDPOINT_SLUG = "/api/v2/rj_gamma/brand-locked-slide-theme-master-kit";

const TRANSITION_TARGETS: Array<"DRAFT" | "VALIDATED" | "COMPILED" | "LOCKED"> = [
  "DRAFT",
  "VALIDATED",
  "COMPILED",
  "LOCKED",
];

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
    headers["Idempotency-Key"] = `r30-f01-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  }
  return headers;
}

function nextStatus(current: string): "DRAFT" | "VALIDATED" | "COMPILED" | "LOCKED" {
  switch (current) {
    case "DRAFT":
      return "VALIDATED";
    case "VALIDATED":
      return "COMPILED";
    case "COMPILED":
      return "LOCKED";
    default:
      return "VALIDATED";
  }
}

export function BrandLockedThemeKitPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: BrandLockedThemeKitPanelProps): React.ReactElement {
  const [kits, setKits] = useState<BrandKitRecord[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [streamPreview, setStreamPreview] = useState<{ kitId: string; payload: string } | null>(
    null,
  );

  // Create form state matching BrandLockedCreateRequest
  const [kitName, setKitName] = useState<string>("");
  const [brandId, setBrandId] = useState<string>("brand_primary");
  const [headingFont, setHeadingFont] = useState<string>("Inter");
  const [bodyFont, setBodyFont] = useState<string>("Inter");
  const [wcagLevel, setWcagLevel] = useState<"AA" | "AAA">("AA");
  const [primaryHex, setPrimaryHex] = useState<string>("#0F172A");
  const [backgroundHex, setBackgroundHex] = useState<string>("#FFFFFF");
  const [targetStatus, setTargetStatus] = useState<"DRAFT" | "VALIDATED" | "COMPILED" | "LOCKED">(
    "COMPILED",
  );

  const loadKits = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to load brand kits (HTTP ${res.status})`);
      }
      const data = (await res.json()) as ListKitsResponse;
      setKits(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load brand kits");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, baseUrl]);

  useEffect(() => {
    void loadKits();
  }, [loadKits]);

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = kitName.trim();
    const trimmedBrand = brandId.trim();
    if (!trimmedName || !trimmedBrand) {
      setError("Kit name and brand ID are required.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        spec: {
          kit_name: trimmedName,
          brand_id: trimmedBrand,
          heading_font: headingFont.trim() || "Inter",
          body_font: bodyFont.trim() || "Inter",
          wcag_level: wcagLevel,
          palette: [
            {
              name: "primary_ink",
              hex_value: primaryHex.trim().toUpperCase(),
              role: "text_primary",
              locked: true,
            },
            {
              name: "surface_bg",
              hex_value: backgroundHex.trim().toUpperCase(),
              role: "background",
              locked: true,
            },
          ],
          assets: [],
          deck_ast: [
            {
              node_id: "root_deck",
              node_type: "deck",
              children: ["slide_1"],
              color_token: "primary_ink",
              background_token: "surface_bg",
            },
            {
              node_id: "slide_1",
              node_type: "slide",
              children: [],
              color_token: "primary_ink",
              background_token: "surface_bg",
            },
          ],
        },
        target_status: targetStatus,
      };

      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "POST",
        headers: buildHeaders(authToken, apiKey, true),
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to create brand kit (HTTP ${res.status})`);
      }
      const created = (await res.json()) as BrandKitRecord;
      setKitName("");
      setNotice(`Created kit "${created.spec.kit_name}" (v${created.version}, ${created.status}).`);
      await loadKits();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create brand kit");
    } finally {
      setSubmitting(false);
    }
  };

  const handleTransition = async (kit: BrandKitRecord) => {
    const next = nextStatus(kit.status);
    setBusyId(kit.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${kit.resource_id}/transition`, {
        method: "PATCH",
        headers: buildHeaders(authToken, apiKey),
        body: JSON.stringify({
          expected_version: kit.version,
          target_status: next,
          reason: `Transitioned from ${kit.status} to ${next} via panel`,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Transition failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as BrandKitRecord;
      setNotice(`Updated "${updated.spec.kit_name}" to ${updated.status} (v${updated.version}).`);
      await loadKits();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to transition brand kit");
    } finally {
      setBusyId(null);
    }
  };

  const handleDownloadTheme = async (kit: BrandKitRecord) => {
    setBusyId(kit.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(
        `${baseUrl}${ENDPOINT_SLUG}/${encodeURIComponent(kit.resource_id)}/theme-export`,
        { headers: buildHeaders(authToken, apiKey), cache: "no-store" },
      );
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody | null;
        throw new Error(body?.message || `Theme export failed (HTTP ${res.status})`);
      }
      const artifact = await res.json();
      if (
        artifact?.kit_id !== kit.resource_id ||
        artifact.schema_version !== "1.0.0" ||
        typeof artifact.css_variables !== "string" ||
        !artifact.tokens ||
        typeof artifact.tokens !== "object" ||
        Array.isArray(artifact.tokens) ||
        typeof artifact.sha256 !== "string" ||
        !/^[a-f0-9]{64}$/.test(artifact.sha256)
      ) {
        throw new Error("The server returned an invalid theme export.");
      }

      const file = new Blob([JSON.stringify(artifact, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(file);
      const link = document.createElement("a");
      try {
        link.href = url;
        link.download = `brand-theme-${kit.resource_id.replace(/[^a-zA-Z0-9_-]/g, "_")}.json`;
        document.body.appendChild(link);
        link.click();
      } finally {
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
      setNotice(`Downloaded theme export for ${kit.spec.kit_name}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to download the theme export");
    } finally {
      setBusyId(null);
    }
  };

  const handleExportStream = async (kit: BrandKitRecord) => {
    setBusyId(kit.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${kit.resource_id}/stream`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Checkpoint stream failed (HTTP ${res.status})`);
      }
      const rawText = await res.text();
      setStreamPreview({
        kitId: kit.resource_id,
        payload: rawText.trim() || "No checkpoints recorded yet.",
      });
      setNotice(`Loaded checkpoint stream artifact for ${kit.resource_id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch checkpoint stream");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (kit: BrandKitRecord) => {
    setBusyId(kit.resource_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${kit.resource_id}`, {
        method: "DELETE",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Delete failed (HTTP ${res.status})`);
      }
      if (streamPreview?.kitId === kit.resource_id) {
        setStreamPreview(null);
      }
      setNotice(`Deleted brand kit ${kit.resource_id}.`);
      await loadKits();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete brand kit");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      role="region"
      aria-label="Brand-Locked Slide Theme Kits"
      aria-busy={loading || submitting}
      className="rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-sm"
    >
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            Brand-Locked Theme Kits (R30-F01)
          </h2>
          <p className="text-xs text-slate-500">
            WCAG-validated palettes, locked DeckAST DAGs, and HMAC checkpoint audit chains.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadKits()}
          disabled={loading}
          aria-label="Refresh brand kits"
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </header>

      <form
        onSubmit={(e) => void handleCreate(e)}
        aria-label="Create brand-locked theme kit"
        className="mb-5 grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Kit Name
          <input
            type="text"
            required
            maxLength={128}
            value={kitName}
            onChange={(e) => setKitName(e.target.value)}
            placeholder="Enterprise Q1 Kit"
            aria-label="Kit name"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Brand ID
          <input
            type="text"
            required
            maxLength={64}
            value={brandId}
            onChange={(e) => setBrandId(e.target.value)}
            placeholder="brand_primary"
            aria-label="Brand ID"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Heading Font
          <input
            type="text"
            required
            maxLength={64}
            value={headingFont}
            onChange={(e) => setHeadingFont(e.target.value)}
            aria-label="Heading font"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Body Font
          <input
            type="text"
            required
            maxLength={64}
            value={bodyFont}
            onChange={(e) => setBodyFont(e.target.value)}
            aria-label="Body font"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Primary Text Hex
          <input
            type="text"
            required
            pattern="^#[0-9A-Fa-f]{6}$"
            value={primaryHex}
            onChange={(e) => setPrimaryHex(e.target.value)}
            aria-label="Primary text hex color"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Background Hex
          <input
            type="text"
            required
            pattern="^#[0-9A-Fa-f]{6}$"
            value={backgroundHex}
            onChange={(e) => setBackgroundHex(e.target.value)}
            aria-label="Background hex color"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          WCAG Level
          <select
            value={wcagLevel}
            onChange={(e) => setWcagLevel(e.target.value as "AA" | "AAA")}
            aria-label="WCAG level"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          >
            <option value="AA">AA (4.5:1)</option>
            <option value="AAA">AAA (7.0:1)</option>
          </select>
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Target Status
          <select
            value={targetStatus}
            onChange={(e) =>
              setTargetStatus(e.target.value as "DRAFT" | "VALIDATED" | "COMPILED" | "LOCKED")
            }
            aria-label="Target status"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          >
            {TRANSITION_TARGETS.map((statusOption) => (
              <option key={statusOption} value={statusOption}>
                {statusOption}
              </option>
            ))}
          </select>
        </label>

        <div className="flex items-end sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            disabled={submitting}
            aria-label="Create brand kit"
            className="rounded-md bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {submitting ? "Creating..." : "Create Theme Kit"}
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

      {loading && kits.length === 0 && (
        <p role="status" aria-live="polite" className="text-sm text-slate-600">
          Loading brand-locked theme kits...
        </p>
      )}

      {!loading && kits.length === 0 && (
        <div
          role="status"
          className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-600"
        >
          No brand-locked theme kits found for this tenant.
        </div>
      )}

      {kits.length > 0 && (
        <ul className="space-y-3" aria-label="Brand kit list">
          {kits.map((kit) => {
            const isBusy = busyId === kit.resource_id;
            const target = nextStatus(kit.status);
            return (
              <li
                key={kit.resource_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3.5"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-slate-900">{kit.spec.kit_name}</p>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                      v{kit.version}
                    </span>
                    <span
                      className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                        kit.degraded_fallback_used
                          ? "bg-amber-100 text-amber-900"
                          : "bg-emerald-100 text-emerald-900"
                      }`}
                    >
                      {kit.degraded_fallback_used ? "DEGRADED_FALLBACK" : kit.status}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-slate-500">
                    {kit.resource_id} · brand: {kit.spec.brand_id} · WCAG {kit.spec.wcag_level} ·
                    HMAC {kit.audit_checksum.slice(0, 12)}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleTransition(kit)}
                    aria-label={`Transition ${kit.spec.kit_name} to ${target}`}
                    className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                  >
                    Transition to {target}
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDownloadTheme(kit)}
                    aria-label={`Download theme for ${kit.spec.kit_name}`}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Download theme
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleExportStream(kit)}
                    aria-label={`View checkpoint stream for ${kit.spec.kit_name}`}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Checkpoints
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDelete(kit)}
                    aria-label={`Delete ${kit.spec.kit_name}`}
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
          aria-label="Checkpoint stream artifact preview"
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3"
        >
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-xs font-semibold text-slate-700">
              SSE Checkpoint Stream ({streamPreview.kitId})
            </h3>
            <button
              type="button"
              onClick={() => setStreamPreview(null)}
              aria-label="Close checkpoint stream preview"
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

export default BrandLockedThemeKitPanel;
