"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface SsoScimAuditPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type IdpProtocol = "SAML2" | "OIDC";

interface RebacTuple {
  tenant_id: string;
  object: string;
  relation: string;
  subject: string;
  mapping: string;
}

interface AuditChainEntry {
  id: string;
  sync_id: string;
  tenant_id: string;
  seq_no: number;
  action: string;
  actor_id: string;
  previous_hash: string;
  entry_hash: string;
  created_at: string;
}

interface SsoScimSyncRecord {
  schema_version: string;
  sync_id: string;
  tenant_id: string;
  status: string;
  version: number;
  idp_protocol: IdpProtocol;
  idp_issuer: string;
  scim_group: string;
  rebac_relation: string;
  rebac_tuples: RebacTuple[];
  tuple_count: number;
  checksum_valid: boolean;
  propagation_latency_ms: number;
  propagation_sla_ok: boolean;
  audit_entries: AuditChainEntry[];
  created_at: string;
  updated_at: string;
}

interface ListSyncsResponse {
  schema_version: string;
  items: SsoScimSyncRecord[];
  count: number;
}

interface VerifyAuditResponse {
  schema_version: string;
  sync_id: string;
  tenant_id: string;
  chain_valid: boolean;
  checksum_valid: boolean;
  entry_count: number;
  broken_at_seq: number | null;
  reason: string | null;
  head_hash: string;
  entries: AuditChainEntry[];
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

const ENDPOINT_PATH = "/api/v2/rj_gamma/sso-saml-oidc-scim-immutable-audit-log";

export function SsoScimAuditPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: SsoScimAuditPanelProps) {
  const [items, setItems] = useState<SsoScimSyncRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [verifyResult, setVerifyResult] = useState<VerifyAuditResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [idpProtocol, setIdpProtocol] = useState<IdpProtocol>("OIDC");
  const [idpIssuer, setIdpIssuer] = useState<string>("https://idp.enterprise.example.com/oauth2");
  const [scimGroup, setScimGroup] = useState<string>("eng-platform");
  const [rebacRelation, setRebacRelation] = useState<string>("editor");
  const [membersInput, setMembersInput] = useState<string>("alice@example.com, bob@example.com");

  const buildHeaders = useCallback(
    (includeJson: boolean, idempotencyKey?: string): HeadersInit => {
      const headers: Record<string, string> = {};
      if (includeJson) {
        headers["Content-Type"] = "application/json";
      }
      if (authToken) {
        headers["Authorization"] = `Bearer ${authToken}`;
      }
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }
      if (idempotencyKey) {
        headers["Idempotency-Key"] = idempotencyKey;
      }
      return headers;
    },
    [authToken, apiKey],
  );

  const extractError = async (res: Response): Promise<string> => {
    try {
      const body = (await res.json()) as ApiErrorBody;
      return body.message ?? body.code ?? `Request failed with status ${res.status}`;
    } catch {
      return `Request failed with status ${res.status}`;
    }
  };

  const loadSyncs = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}`, {
        method: "GET",
        headers: buildHeaders(false),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      const data = (await res.json()) as ListSyncsResponse;
      setItems(data.items);
      if (data.items.length > 0 && !selectedId) {
        setSelectedId(data.items[0].sync_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load SSO/SCIM configurations.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, buildHeaders, selectedId]);

  useEffect(() => {
    void loadSyncs();
  }, [loadSyncs]);

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setLoading(true);
    setError(null);
    const members = membersInput
      .split(",")
      .map((m) => m.trim())
      .filter((m) => m.length > 0);
    const idempotencyKey = `f27-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}`, {
        method: "POST",
        headers: buildHeaders(true, idempotencyKey),
        body: JSON.stringify({
          idp_protocol: idpProtocol,
          idp_issuer: idpIssuer,
          scim_group: scimGroup,
          rebac_relation: rebacRelation,
          members,
        }),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      const created = (await res.json()) as SsoScimSyncRecord;
      setSelectedId(created.sync_id);
      setVerifyResult(null);
      await loadSyncs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create SSO/SCIM sync.");
    } finally {
      setLoading(false);
    }
  };

  const handleTogglePause = async (record: SsoScimSyncRecord): Promise<void> => {
    setLoading(true);
    setError(null);
    const nextStatus = record.status === "PAUSED" ? "ACTIVE" : "PAUSED";
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${record.sync_id}`, {
        method: "PATCH",
        headers: buildHeaders(true),
        body: JSON.stringify({
          expected_version: record.version,
          status: nextStatus,
        }),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      await loadSyncs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update SSO/SCIM sync.");
    } finally {
      setLoading(false);
    }
  };

  const handlePropagateScim = async (record: SsoScimSyncRecord): Promise<void> => {
    setLoading(true);
    setError(null);
    const members = membersInput
      .split(",")
      .map((m) => m.trim())
      .filter((m) => m.length > 0);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${record.sync_id}/propagate-scim`, {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({
          scim_group: record.scim_group,
          rebac_relation: record.rebac_relation,
          members,
          reason: "manual_panel_propagation",
        }),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      setSelectedId(record.sync_id);
      await loadSyncs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to propagate SCIM tuples.");
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyAudit = async (syncId: string): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${syncId}/verify-audit`, {
        method: "GET",
        headers: buildHeaders(false),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      const data = (await res.json()) as VerifyAuditResponse;
      setSelectedId(syncId);
      setVerifyResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to verify audit hash chain.");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (syncId: string): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_PATH}/${syncId}`, {
        method: "DELETE",
        headers: buildHeaders(false),
        cache: "no-store",
      });
      if (!res.ok) {
        setError(await extractError(res));
        return;
      }
      if (selectedId === syncId) {
        setSelectedId("");
        setVerifyResult(null);
      }
      await loadSyncs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete SSO/SCIM sync.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            SSO (SAML/OIDC), SCIM &amp; Immutable Audit Log
          </h2>
          <p className="text-sm text-slate-500">
            Enterprise identity sync, SCIM-to-ReBAC tuple propagation (&lt;50ms SLA), and hash-chained audit verification.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadSyncs()}
          disabled={loading}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      {error && (
        <div role="alert" className="mb-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </div>
      )}

      <form onSubmit={(e) => void handleCreate(e)} className="mb-6 grid gap-3 rounded-lg bg-slate-50 p-4 md:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          IdP Protocol
          <select
            value={idpProtocol}
            onChange={(e) => setIdpProtocol(e.target.value as IdpProtocol)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            <option value="OIDC">OIDC</option>
            <option value="SAML2">SAML2</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          IdP Issuer (HTTPS)
          <input
            type="url"
            required
            value={idpIssuer}
            onChange={(e) => setIdpIssuer(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          SCIM Group
          <input
            type="text"
            required
            value={scimGroup}
            onChange={(e) => setScimGroup(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          ReBAC Relation
          <input
            type="text"
            required
            value={rebacRelation}
            onChange={(e) => setRebacRelation(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700 md:col-span-2">
          SCIM Members (comma-separated)
          <input
            type="text"
            value={membersInput}
            onChange={(e) => setMembersInput(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </label>
        <div className="md:col-span-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Create SSO/SCIM Sync
          </button>
        </div>
      </form>

      <div className="space-y-3">
        {items.length === 0 && !loading ? (
          <p className="text-sm text-slate-500">No SSO/SCIM sync configurations found.</p>
        ) : (
          items.map((record) => (
            <article key={record.sync_id} className="rounded-lg border border-slate-200 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-slate-900">
                    {record.idp_protocol} &middot; {record.scim_group} &rarr; role:{record.rebac_relation}#member
                  </div>
                  <div className="text-xs text-slate-500">
                    {record.idp_issuer} &middot; v{record.version} &middot; Status: {record.status} &middot; Tuples: {record.tuple_count}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => void handlePropagateScim(record)}
                    className="rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                  >
                    Propagate SCIM
                  </button>
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => void handleVerifyAudit(record.sync_id)}
                    className="rounded-md border border-emerald-600 px-2.5 py-1 text-xs font-medium text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
                  >
                    Verify Audit Chain
                  </button>
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => void handleTogglePause(record)}
                    className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    {record.status === "PAUSED" ? "Resume" : "Pause"}
                  </button>
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => void handleDelete(record.sync_id)}
                    className="rounded-md border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>
              </div>
            </article>
          ))
        )}
      </div>

      {verifyResult && (
        <div className="mt-6 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <div className="mb-1 text-sm font-semibold text-slate-900">
            Audit Chain Verification ({verifyResult.sync_id}):{" "}
            <span className={verifyResult.chain_valid ? "text-emerald-700" : "text-red-700"}>
              {verifyResult.chain_valid ? "VALID" : "TAMPERED / INVALID"}
            </span>
          </div>
          <div className="text-xs text-slate-600">
            Entries: {verifyResult.entry_count} &middot; Head Hash: {verifyResult.head_hash.slice(0, 16)}...
          </div>
        </div>
      )}
    </section>
  );
}
