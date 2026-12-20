"use client";

import React, { useCallback, useEffect, useState } from "react";

export type ComplianceRegion = "GDPR" | "DPDP" | "CCPA" | "LGPD";
export type BundleStatus = "DRAFT" | "ACTIVE" | "ARCHIVED";
export type TextDirection = "ltr" | "rtl";

export interface I18nMessageKeyRecord {
  id: string;
  msg_key: string;
  icu_template: string;
  validated: boolean;
}

export interface I18nComplianceMetadata {
  framework?: string;
  data_residency?: string;
  consent_required?: boolean;
  dpo_contact_required?: boolean;
  retention_days?: number;
}

export interface I18nBundleRecord {
  schema_version: string;
  id: string;
  bundle_id: string;
  tenant_id: string;
  status: BundleStatus;
  version: number;
  locale: string;
  text_direction: TextDirection;
  compliance_region: ComplianceRegion;
  compliance: I18nComplianceMetadata;
  messages: Record<string, string>;
  message_keys: I18nMessageKeyRecord[];
  gzip_bytes: number;
  max_gzip_bytes: number;
  sla_ok: boolean;
  bundle_sha256: string;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  created_at: string;
  updated_at: string;
}

interface I18nBundleListResponse {
  schema_version: string;
  items: I18nBundleRecord[];
  total: number;
}

interface ApiErrorBody {
  code?: string;
  message?: string;
}

export interface I18nRtlCompliancePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

const ENDPOINT_PREFIX = "/api/v2/rj_gamma/full-i18n-rtl-regional-compliance-pack";
const COMPLIANCE_REGIONS: ComplianceRegion[] = ["GDPR", "DPDP", "CCPA", "LGPD"];
const BUNDLE_STATUSES: BundleStatus[] = ["DRAFT", "ACTIVE", "ARCHIVED"];

export function I18nRtlCompliancePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: I18nRtlCompliancePanelProps): React.ReactElement {
  const [bundles, setBundles] = useState<I18nBundleRecord[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const [locale, setLocale] = useState<string>("ar-SA");
  const [complianceRegion, setComplianceRegion] = useState<ComplianceRegion>("GDPR");
  const [messagesInput, setMessagesInput] = useState<string>(
    JSON.stringify({ greeting: "Hello {name}", welcome: "Welcome to RJ Gamma" }, null, 2)
  );
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editVersion, setEditVersion] = useState<number>(1);
  const [editStatus, setEditStatus] = useState<BundleStatus>("ACTIVE");
  const [editRegion, setEditRegion] = useState<ComplianceRegion>("GDPR");
  const [editMessagesInput, setEditMessagesInput] = useState<string>("{}");

  const endpointUrl = `${baseUrl}${ENDPOINT_PREFIX}`;

  const buildHeaders = useCallback(
    (extra?: Record<string, string>): Record<string, string> => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...extra,
      };
      if (authToken) {
        headers["Authorization"] = `Bearer ${authToken}`;
      }
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadBundles = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpointUrl, {
        method: "GET",
        headers: buildHeaders(),
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(errBody.message ?? `Failed to load bundles (${res.status})`);
      }
      const data = (await res.json()) as I18nBundleListResponse;
      setBundles(data.items);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Failed to load i18n bundles.";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [buildHeaders, endpointUrl]);

  useEffect(() => {
    void loadBundles();
  }, [loadBundles]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    setError(null);
    setStatusMessage(null);

    let parsedMessages: Record<string, string>;
    try {
      const raw: unknown = JSON.parse(messagesInput);
      if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
        throw new Error("Messages JSON must be a flat key/value object.");
      }
      parsedMessages = {};
      for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
        if (typeof v !== "string") {
          throw new Error(`Value for key '${k}' must be a string.`);
        }
        parsedMessages[k] = v;
      }
    } catch (parseErr: unknown) {
      setError(parseErr instanceof Error ? parseErr.message : "Invalid JSON.");
      return;
    }

    const idempotencyKey = `ui-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    try {
      const res = await fetch(endpointUrl, {
        method: "POST",
        headers: buildHeaders({ "Idempotency-Key": idempotencyKey }),
        body: JSON.stringify({
          locale: locale.trim(),
          compliance_region: complianceRegion,
          status: "ACTIVE",
          messages: parsedMessages,
        }),
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(errBody.message ?? `Create failed (${res.status})`);
      }
      const created = (await res.json()) as I18nBundleRecord;
      setStatusMessage(
        `Created ${created.locale} (${created.text_direction.toUpperCase()}) bundle — ${created.gzip_bytes} bytes gzip.`
      );
      await loadBundles();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Create failed.");
    }
  };

  const startEdit = (bundle: I18nBundleRecord): void => {
    setEditingId(bundle.bundle_id);
    setEditVersion(bundle.version);
    setEditStatus(bundle.status);
    setEditRegion(bundle.compliance_region);
    setEditMessagesInput(JSON.stringify(bundle.messages, null, 2));
    setError(null);
    setStatusMessage(null);
  };

  const handlePatch = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    if (!editingId) {
      return;
    }
    setError(null);
    setStatusMessage(null);

    let parsedMessages: Record<string, string>;
    try {
      const raw: unknown = JSON.parse(editMessagesInput);
      if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
        throw new Error("Messages JSON must be a flat key/value object.");
      }
      parsedMessages = {};
      for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
        if (typeof v !== "string") {
          throw new Error(`Value for key '${k}' must be a string.`);
        }
        parsedMessages[k] = v;
      }
    } catch (parseErr: unknown) {
      setError(parseErr instanceof Error ? parseErr.message : "Invalid JSON.");
      return;
    }

    try {
      const res = await fetch(`${endpointUrl}/${editingId}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: editVersion,
          status: editStatus,
          compliance_region: editRegion,
          messages: parsedMessages,
        }),
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(errBody.message ?? `Update failed (${res.status})`);
      }
      const updated = (await res.json()) as I18nBundleRecord;
      setEditingId(null);
      setStatusMessage(`Updated ${updated.bundle_id} to v${updated.version}.`);
      await loadBundles();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Update failed.");
    }
  };

  const handleDownloadBundle = async (bundle: I18nBundleRecord): Promise<void> => {
    setError(null);
    try {
      const headers: Record<string, string> = {};
      if (authToken) {
        headers["Authorization"] = `Bearer ${authToken}`;
      }
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }
      const res = await fetch(`${endpointUrl}/${bundle.bundle_id}/bundle`, {
        method: "GET",
        headers,
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(errBody.message ?? `Download failed (${res.status})`);
      }
      const blob = await res.blob();
      const shaHeader = res.headers.get("X-Artifact-SHA256") ?? "";
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${bundle.locale}-${bundle.bundle_id}.json.gz`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setStatusMessage(
        `Downloaded ${bundle.locale} gzipped bundle (${blob.size} bytes${shaHeader ? `, SHA-256: ${shaHeader.slice(0, 12)}...` : ""}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Download failed.");
    }
  };

  const handleDelete = async (bundleId: string): Promise<void> => {
    setError(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${endpointUrl}/${bundleId}`, {
        method: "DELETE",
        headers: buildHeaders(),
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(errBody.message ?? `Delete failed (${res.status})`);
      }
      if (editingId === bundleId) {
        setEditingId(null);
      }
      setStatusMessage(`Deleted bundle ${bundleId}.`);
      await loadBundles();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Delete failed.");
    }
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            i18n, RTL &amp; Regional Compliance Packs (R30-F33)
          </h2>
          <p className="text-sm text-slate-600">
            Manage ICU-validated locale override bundles (&lt; 15KB gzipped SLA) with automatic RTL detection.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadBundles()}
          disabled={loading}
          className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {error ? (
        <div role="alert" className="mb-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </div>
      ) : null}

      {statusMessage ? (
        <div className="mb-4 rounded border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-700">
          {statusMessage}
        </div>
      ) : null}

      <form onSubmit={(e) => void handleCreate(e)} className="mb-6 space-y-3 rounded border border-slate-200 p-4">
        <h3 className="text-sm font-semibold text-slate-800">Create Locale Bundle</h3>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="block text-sm">
            <span className="mb-1 block text-slate-700">Locale</span>
            <input
              type="text"
              value={locale}
              onChange={(e) => setLocale(e.target.value)}
              required
              placeholder="en-US, ar-SA, he-IL"
              className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
            />
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-slate-700">Compliance Region</span>
            <select
              value={complianceRegion}
              onChange={(e) => setComplianceRegion(e.target.value as ComplianceRegion)}
              className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
            >
              {COMPLIANCE_REGIONS.map((region) => (
                <option key={region} value={region}>
                  {region}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label className="block text-sm">
          <span className="mb-1 block text-slate-700">ICU Messages (JSON)</span>
          <textarea
            rows={4}
            value={messagesInput}
            onChange={(e) => setMessagesInput(e.target.value)}
            required
            className="w-full rounded border border-slate-300 px-3 py-1.5 font-mono text-xs"
          />
        </label>
        <button
          type="submit"
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          Create Bundle
        </button>
      </form>

      {editingId ? (
        <form onSubmit={(e) => void handlePatch(e)} className="mb-6 space-y-3 rounded border border-amber-200 bg-amber-50 p-4">
          <h3 className="text-sm font-semibold text-amber-900">
            Edit Bundle {editingId} (v{editVersion})
          </h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-sm">
              <span className="mb-1 block text-slate-700">Status</span>
              <select
                value={editStatus}
                onChange={(e) => setEditStatus(e.target.value as BundleStatus)}
                className="w-full rounded border border-slate-300 bg-white px-3 py-1.5 text-sm"
              >
                {BUNDLE_STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-sm">
              <span className="mb-1 block text-slate-700">Compliance Region</span>
              <select
                value={editRegion}
                onChange={(e) => setEditRegion(e.target.value as ComplianceRegion)}
                className="w-full rounded border border-slate-300 bg-white px-3 py-1.5 text-sm"
              >
                {COMPLIANCE_REGIONS.map((region) => (
                  <option key={region} value={region}>
                    {region}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label className="block text-sm">
            <span className="mb-1 block text-slate-700">ICU Messages (JSON)</span>
            <textarea
              rows={4}
              value={editMessagesInput}
              onChange={(e) => setEditMessagesInput(e.target.value)}
              className="w-full rounded border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs"
            />
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              className="rounded bg-amber-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-800"
            >
              Save Changes
            </button>
            <button
              type="button"
              onClick={() => setEditingId(null)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-slate-600">
              <th className="py-2 pr-3">Locale</th>
              <th className="py-2 pr-3">Direction</th>
              <th className="py-2 pr-3">Region</th>
              <th className="py-2 pr-3">Gzip Size</th>
              <th className="py-2 pr-3">Status</th>
              <th className="py-2 pr-3">Version</th>
              <th className="py-2">Actions</th>
            </tr>
          </thead>
          <tbody>
            {bundles.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-6 text-center text-slate-500">
                  {loading ? "Loading bundles..." : "No i18n override bundles found."}
                </td>
              </tr>
            ) : (
              bundles.map((bundle) => (
                <tr key={bundle.bundle_id} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-medium text-slate-900">{bundle.locale}</td>
                  <td className="py-2 pr-3 uppercase">{bundle.text_direction}</td>
                  <td className="py-2 pr-3">{bundle.compliance_region}</td>
                  <td className="py-2 pr-3">
                    {bundle.gzip_bytes} B / {bundle.max_gzip_bytes} B
                  </td>
                  <td className="py-2 pr-3">{bundle.status}</td>
                  <td className="py-2 pr-3">v{bundle.version}</td>
                  <td className="flex flex-wrap gap-2 py-2">
                    <button
                      type="button"
                      onClick={() => void handleDownloadBundle(bundle)}
                      className="rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Download .gz
                    </button>
                    <button
                      type="button"
                      onClick={() => startEdit(bundle)}
                      className="rounded border border-amber-300 px-2 py-1 text-xs font-medium text-amber-800 hover:bg-amber-50"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDelete(bundle.bundle_id)}
                      className="rounded border border-red-300 px-2 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
