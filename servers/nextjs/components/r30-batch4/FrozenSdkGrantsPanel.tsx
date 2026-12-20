"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface FrozenSdkGrantsPanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface SdkArtifactResult {
  artifact_id: string;
  language: string;
  package_name: string;
  schema_sha256: string;
  codegen_manifest: {
    entry_file: string;
    client_class: string;
    toolchain: string;
    operation_count: number;
  };
}

interface SdkGrantResult {
  grant_id: string;
  sdk_language: string;
  contract_version: string;
  status: string;
  version: number;
  schema_sha256: string;
  frozen_schema_sha256: string;
  validation_ms: number;
  sla_within_15ms: boolean;
  key_digest: {
    key_prefix: string;
    token_sha256: string;
    token_hmac_sha256: string;
  };
  artifacts?: SdkArtifactResult[];
}

const LANGUAGES = ["typescript", "python", "go", "rust"] as const;
const DEFAULT_BASE_URL = "/api/v2/rj_gamma/frozen-v1-0-openapi-grpc-typed-client-sdks";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): SdkGrantResult[] {
  if (Array.isArray(payload)) return payload as SdkGrantResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as SdkGrantResult[];
    if (Array.isArray(obj.data)) return obj.data as SdkGrantResult[];
    if (Array.isArray(obj.results)) return obj.results as SdkGrantResult[];
  }
  return [];
}

export function FrozenSdkGrantsPanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: FrozenSdkGrantsPanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [language, setLanguage] = useState<(typeof LANGUAGES)[number]>("typescript");
  const [keyLabel, setKeyLabel] = useState("ci-sdk-v1-key");
  const [scopesInput, setScopesInput] = useState("decks:read,exports:read");
  const [grants, setGrants] = useState<SdkGrantResult[]>([]);
  const [grant, setGrant] = useState<SdkGrantResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f16-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadGrants = useCallback(async () => {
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
      setGrants(list);
      if (list.length > 0) {
        setGrant((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadGrants();
    }
  }, [authToken, apiKey, loadGrants]);

  const handleCreateGrant = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const scopes = scopesInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          sdk_language: language,
          contract_version: "v1.0",
          key_label: keyLabel,
          scopes: scopes.length > 0 ? scopes : ["decks:read"],
          target_languages: [...LANGUAGES],
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Grant creation failed (${res.status})`));
      } else {
        const created = body as SdkGrantResult;
        setGrant(created);
        setGrants((prev) => [created, ...prev.filter((item) => item.grant_id !== created.grant_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleRotate = async () => {
    if (!grant) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${grant.grant_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: grant.version, status: "ROTATED" }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as SdkGrantResult;
        setGrant(updated);
        setGrants((prev) => prev.map((item) => (item.grant_id === updated.grant_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Rotation failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!grant) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${grant.grant_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = grant.grant_id;
        setGrants((prev) => prev.filter((item) => item.grant_id !== deletedId));
        setGrant(null);
        await loadGrants();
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
    <section
      aria-labelledby="r30-f16-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <h2 id="r30-f16-heading" className="text-lg font-semibold text-slate-900">
        R30-F16: Frozen v1.0 OpenAPI/gRPC &amp; Typed Client SDKs
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic SHA-256 schema freeze lock, scoped API key digests (SHA-256 + HMAC-SHA256), and multi-language typed SDK manifests under a 15ms validation SLA.
      </p>
      <form onSubmit={handleCreateGrant} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f16-sdk-language" className="block text-xs font-medium text-slate-700">
              Primary SDK Language
            </label>
            <select
              id="f16-sdk-language"
              value={language}
              onChange={(e) => setLanguage(e.target.value as (typeof LANGUAGES)[number])}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            >
              {LANGUAGES.map((lang) => (
                <option key={lang} value={lang}>
                  {lang}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="f16-key-label" className="block text-xs font-medium text-slate-700">
              API Key Label
            </label>
            <input
              id="f16-key-label"
              value={keyLabel}
              onChange={(e) => setKeyLabel(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
              required
            />
          </div>
          <div>
            <label htmlFor="f16-scopes" className="block text-xs font-medium text-slate-700">
              Scopes (comma-separated)
            </label>
            <input
              id="f16-scopes"
              value={scopesInput}
              onChange={(e) => setScopesInput(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
              required
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Generating..." : "Issue Grant & Codegen v1.0 SDKs"}
          </button>
          {(authToken || apiKey) && (
            <button
              type="button"
              onClick={() => void loadGrants()}
              disabled={loading}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh ({grants.length})
            </button>
          )}
          {grant && (
            <>
              <button
                type="button"
                onClick={handleRotate}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700"
              >
                Rotate Key (v{grant.version})
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700"
              >
                Revoke &amp; Archive
              </button>
            </>
          )}
        </div>
      </form>
      {error && (
        <div
          role="alert"
          className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}
      {grants.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {grants.map((item) => (
            <button
              key={item.grant_id}
              type="button"
              onClick={() => setGrant(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                grant?.grant_id === item.grant_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.sdk_language} — {item.grant_id.slice(0, 12)} ({item.status})
            </button>
          ))}
        </div>
      )}
      {grant && (
        <div className="mt-4 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {grant.grant_id} — <span className="font-mono">{grant.status}</span> ({grant.contract_version})
          </div>
          <div className="text-xs text-slate-600">
            Key Prefix: <span className="font-mono">{grant.key_digest.key_prefix}</span> | Validation: {grant.validation_ms}ms ({grant.sla_within_15ms ? "SLA OK" : "SLA BREACH"})
          </div>
          <div className="truncate text-xs text-slate-600">
            Frozen SHA-256: <span className="font-mono">{grant.frozen_schema_sha256}</span>
          </div>
          {grant.artifacts && grant.artifacts.length > 0 && (
            <ul className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {grant.artifacts.map((art) => (
                <li
                  key={art.artifact_id}
                  className="rounded border border-slate-200 bg-white px-3 py-2 text-xs"
                >
                  <div className="font-semibold text-slate-800">
                    {art.language} — {art.package_name}
                  </div>
                  <div className="text-slate-600">
                    {art.codegen_manifest.entry_file} ({art.codegen_manifest.operation_count} ops)
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export default FrozenSdkGrantsPanel;
