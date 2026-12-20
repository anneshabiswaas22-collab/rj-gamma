"use client";

import React, { useCallback, useState } from "react";

export interface TypedMcpServerPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
  defaultCapabilityToken?: string;
}

interface McpInvocationRecord {
  resource_id: string;
  invocation_id: string;
  tool_name: string;
  status: string;
  approval_state: string;
  version: number;
  policy_overhead_ms: number;
  sla_within_8ms_p99: boolean;
  schema_digest: string;
  required_capability: string;
  checksum_valid: boolean;
  high_risk: boolean;
  degraded_fallback: boolean;
}

const TOOL_DEFAULTS: Record<string, string> = {
  "slides.read_outline": JSON.stringify({ deck_id: "deck-101", include_notes: true }, null, 2),
  "slides.export_pdf": JSON.stringify({ deck_id: "deck-101", dpi: 150 }, null, 2),
  "slides.update_metadata": JSON.stringify(
    { deck_id: "deck-101", title: "Q4 Board Review", tags: ["finance"] },
    null,
    2
  ),
  "workspace.delete_deck": JSON.stringify(
    { deck_id: "deck-999", reason: "Superseded draft", hard_delete: false },
    null,
    2
  ),
  "workspace.bulk_revoke_shares": JSON.stringify(
    { resource_ids: ["deck-1", "deck-2"], notify_users: true },
    null,
    2
  ),
};

export function TypedMcpServerPanel({
  apiBaseUrl = "/api/v2/rj_gamma/typed-mcp-server-tool-schema-contract",
  authToken,
  apiKey,
  defaultCapabilityToken = "",
}: TypedMcpServerPanelProps) {
  const [toolName, setToolName] = useState("slides.read_outline");
  const [paramsJson, setParamsJson] = useState(TOOL_DEFAULTS["slides.read_outline"]);
  const [capabilityToken, setCapabilityToken] = useState(defaultCapabilityToken);
  const [invocation, setInvocation] = useState<McpInvocationRecord | null>(null);
  const [items, setItems] = useState<McpInvocationRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (capabilityToken.trim()) {
        headers["X-MCP-Capability-Token"] = capabilityToken.trim();
      }
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f12-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey, capabilityToken]
  );

  const refreshList = useCallback(async () => {
    const res = await fetch(apiBaseUrl, {
      method: "GET",
      credentials: "include",
      headers: buildHeaders(false),
    });
    if (res.ok) {
      const body = await res.json();
      setItems((body.items ?? []) as McpInvocationRecord[]);
    }
  }, [apiBaseUrl, buildHeaders]);

  const handleInvoke = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const parsed = JSON.parse(paramsJson) as Record<string, unknown>;
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          tool_name: toolName,
          parameters: parsed,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Invocation failed (${res.status})`);
      } else {
        setInvocation(body as McpInvocationRecord);
        await refreshList();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid JSON or network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDecision = async (decision: "approve" | "reject" | "execute") => {
    if (!invocation) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${invocation.resource_id}/approve`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: invocation.version, decision }),
      });
      const body = await res.json();
      if (!res.ok) setError(body.message || `Decision failed (${res.status})`);
      else {
        setInvocation(body as McpInvocationRecord);
        await refreshList();
      }
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!invocation) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${invocation.resource_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setInvocation(null);
        await refreshList();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f12-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 id="r30-f12-heading" className="text-lg font-semibold text-slate-900">
            R30-F12: Typed MCP Server &amp; Tool-Schema Contract
          </h2>
          <p className="text-sm text-slate-600">
            Strict JSON-Schema validation, R22 HMAC capability verification, and HITL approval gates.
          </p>
        </div>
        <button
          type="button"
          onClick={refreshList}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh Invocations
        </button>
      </div>

      <form onSubmit={handleInvoke} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="f12-tool" className="block text-xs font-medium text-slate-700">
              MCP Tool
            </label>
            <select
              id="f12-tool"
              value={toolName}
              onChange={(e) => {
                const next = e.target.value;
                setToolName(next);
                setParamsJson(TOOL_DEFAULTS[next] ?? "{}");
              }}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm"
            >
              {Object.keys(TOOL_DEFAULTS).map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="f12-cap" className="block text-xs font-medium text-slate-700">
              R22 Capability Token
            </label>
            <input
              id="f12-cap"
              type="text"
              value={capabilityToken}
              onChange={(e) => setCapabilityToken(e.target.value)}
              placeholder="r22cap1.<payload>.<signature>"
              className="mt-1 w-full rounded-md border border-slate-300 p-2 font-mono text-xs"
            />
          </div>
        </div>

        <div>
          <label htmlFor="f12-params" className="block text-xs font-medium text-slate-700">
            Typed Parameters (JSON)
          </label>
          <textarea
            id="f12-params"
            rows={5}
            value={paramsJson}
            onChange={(e) => setParamsJson(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 p-2 font-mono text-xs text-slate-900"
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Validating..." : "Invoke MCP Tool"}
          </button>
          {invocation?.approval_state === "PENDING_APPROVAL" && (
            <>
              <button
                type="button"
                onClick={() => handleDecision("approve")}
                disabled={loading}
                className="rounded-md bg-emerald-600 px-3 py-2 text-sm font-medium text-white hover:bg-emerald-700"
              >
                Approve
              </button>
              <button
                type="button"
                onClick={() => handleDecision("reject")}
                disabled={loading}
                className="rounded-md bg-amber-600 px-3 py-2 text-sm font-medium text-white hover:bg-amber-700"
              >
                Reject
              </button>
            </>
          )}
          {invocation?.approval_state === "APPROVED" && (
            <button
              type="button"
              onClick={() => handleDecision("execute")}
              disabled={loading}
              className="rounded-md bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700"
            >
              Execute Approved
            </button>
          )}
          {invocation && (
            <button
              type="button"
              onClick={handleDelete}
              disabled={loading}
              className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50"
            >
              Delete Invocation
            </button>
          )}
        </div>
      </form>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {invocation && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            <span className="font-mono">{invocation.tool_name}</span> — {invocation.status} (v
            {invocation.version})
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Approval: {invocation.approval_state} | Overhead: {invocation.policy_overhead_ms}ms (
            {invocation.sla_within_8ms_p99 ? "SLA OK" : "SLA Breach"}) | Scope:{" "}
            {invocation.required_capability}
          </div>
          <div className="mt-1 font-mono text-xs text-slate-500">
            Digest: {invocation.schema_digest.slice(0, 16)}... | Checksum Valid:{" "}
            {String(invocation.checksum_valid)}
          </div>
        </div>
      )}

      {items.length > 0 && (
        <div className="mt-3 text-xs text-slate-600">
          Recent Invocations: {items.length} tracked for tenant.
        </div>
      )}
    </section>
  );
}

export default TypedMcpServerPanel;
