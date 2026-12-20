"use client";

import React, { useCallback, useState } from "react";

export interface McpSlidePatchServerPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface McpPatchSessionRecord {
  id: string;
  deck_id: string;
  transport_mode: string;
  oauth_scope: string;
  agent_client_id: string;
  patch_ops_count: number;
  latency_ms: number;
  status: string;
  version: number;
}

export function McpSlidePatchServerPanel({
  authToken = "",
  apiKey = "",
  baseUrl = "",
}: McpSlidePatchServerPanelProps) {
  const [items, setItems] = useState<McpPatchSessionRecord[]>([]);
  const [deckId, setDeckId] = useState("deck-q4-board-001");
  const [transportMode, setTransportMode] = useState<"stdio" | "sse">("stdio");
  const [oauthScope, setOauthScope] = useState("deck:read deck:write");
  const [agentClientId, setAgentClientId] = useState("mcp-agent-claude");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }, [authToken, apiKey]);

  const endpoint = `${baseUrl}/api/v2/r30-f77/mcp-slide-patch-server`;

  const loadItems = useCallback(async () => {
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, { headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} MCP patch session(s).`);
    } catch (err) {
      setStatusMsg(`Load failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [endpoint, buildHeaders]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { ...buildHeaders(), "Idempotency-Key": `f77-ui-${Date.now()}` },
        body: JSON.stringify({
          deck_id: deckId,
          transport_mode: transportMode,
          oauth_scope: oauthScope,
          agent_client_id: agentClientId,
          patch_ops: [{ op: "replace", slide_index: 0, path: "/title", value: "Updated Title" }],
          latency_ms: 14.2,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = await res.json();
      setStatusMsg(
        `Applied patch session ${created.id} on ${created.deck_id} (${created.transport_mode}, ${created.patch_ops_count} op(s)).`
      );
      await loadItems();
    } catch (err) {
      setStatusMsg(`Create failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleRollback = async (item: McpPatchSessionRecord) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${item.id}`, {
        method: "PATCH",
        headers: buildHeaders(),
        body: JSON.stringify({
          expected_version: item.version,
          status: "rolled_back",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Rolled back patch session ${item.id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Rollback failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: string) => {
    setLoading(true);
    try {
      const res = await fetch(`${endpoint}/${id}`, { method: "DELETE", headers: buildHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMsg(`Deleted MCP patch session ${id}.`);
      await loadItems();
    } catch (err) {
      setStatusMsg(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f77-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f77-heading" className="text-lg font-semibold">
            R30-F77: MCP Deck-Authoring &amp; Slide-Patch Server
          </h2>
          <p className="text-xs text-gray-600">
            Execute surgical slide patches over stdio or SSE with OAuth scope enforcement and immutable pre-patch undo snapshots.
          </p>
        </div>
        <button
          type="button"
          onClick={loadItems}
          disabled={loading}
          className="rounded border px-3 py-1 text-xs font-medium hover:bg-gray-100"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="text-xs font-medium">
          Deck ID
          <input
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Transport Mode
          <select
            value={transportMode}
            onChange={(e) => setTransportMode(e.target.value as "stdio" | "sse")}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="stdio">stdio</option>
            <option value="sse">sse</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          OAuth Scope
          <input
            value={oauthScope}
            onChange={(e) => setOauthScope(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Agent Client ID
          <input
            value={agentClientId}
            onChange={(e) => setAgentClientId(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <div className="md:col-span-4">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Apply Slide Patch Session
          </button>
        </div>
      </form>

      {statusMsg && (
        <p role="status" className="mt-2 text-xs text-gray-700">
          {statusMsg}
        </p>
      )}

      <ul className="mt-3 space-y-2">
        {items.map((item) => (
          <li key={item.id} className="flex items-center justify-between rounded border p-2 text-xs">
            <div>
              <span className="font-semibold">{item.deck_id}</span> [{item.transport_mode}] —{" "}
              {item.agent_client_id}, {item.patch_ops_count} op(s), {item.latency_ms}ms ({item.status}, v{item.version})
            </div>
            <div className="flex gap-2">
              {item.status !== "rolled_back" && (
                <button
                  type="button"
                  onClick={() => handleRollback(item)}
                  className="rounded border px-2 py-0.5 text-gray-700 hover:bg-gray-100"
                >
                  Rollback
                </button>
              )}
              <button
                type="button"
                onClick={() => handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
