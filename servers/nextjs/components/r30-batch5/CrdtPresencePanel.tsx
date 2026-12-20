"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface CrdtPresencePanelProps {
  apiBaseUrl?: string;
  baseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface PeerPresenceCursor {
  actor_id: string;
  cursor_path: string;
  selection_start: number;
  selection_end: number;
  display_name: string;
  lamport_ts: number;
  updated_at: string;
}

interface CrdtSessionResult {
  session_id: string;
  document_id: string;
  status: string;
  version: number;
  lamport_clock: number;
  op_count: number;
  state: Record<string, unknown>;
  presence: Record<string, PeerPresenceCursor>;
  convergence_ms: number;
  convergence_sla_ok: boolean;
}

const DEFAULT_BASE_URL = "/api/v2/rj_gamma/r11-crdt-multiplayer-co-editing-presence";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): CrdtSessionResult[] {
  if (Array.isArray(payload)) return payload as CrdtSessionResult[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as CrdtSessionResult[];
    if (Array.isArray(obj.data)) return obj.data as CrdtSessionResult[];
    if (Array.isArray(obj.results)) return obj.results as CrdtSessionResult[];
  }
  return [];
}

export function CrdtPresencePanel({
  apiBaseUrl,
  baseUrl,
  authToken,
  apiKey,
}: CrdtPresencePanelProps) {
  const resolvedBaseUrl = baseUrl ?? apiBaseUrl ?? DEFAULT_BASE_URL;

  const [documentId, setDocumentId] = useState("deck_live_001");
  const [fieldPath, setFieldPath] = useState("slides.0.title");
  const [opValue, setOpValue] = useState("Q4 Strategy");
  const [sessions, setSessions] = useState<CrdtSessionResult[]>([]);
  const [session, setSession] = useState<CrdtSessionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f22-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadSessions = useCallback(async () => {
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
      setSessions(list);
      if (list.length > 0) {
        setSession((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, resolvedBaseUrl]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadSessions();
    }
  }, [authToken, apiKey, loadSessions]);

  const handleCreateSession = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(resolvedBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          document_id: documentId,
          initial_state: { "slides.0.title": "Untitled Deck" },
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as CrdtSessionResult;
        setSession(created);
        setSessions((prev) => [created, ...prev.filter((item) => item.session_id !== created.session_id)]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleApplyOp = async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${session.session_id}/apply-op`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          field_path: fieldPath,
          value: opValue,
          lamport_ts: session.lamport_clock + 1,
          presence: {
            cursor_path: fieldPath,
            selection_start: 0,
            selection_end: opValue.length,
          },
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as CrdtSessionResult;
        setSession(updated);
        setSessions((prev) => prev.map((item) => (item.session_id === updated.session_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Apply op failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleLock = async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${session.session_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: session.version, status: "LOCKED" }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as CrdtSessionResult;
        setSession(updated);
        setSessions((prev) => prev.map((item) => (item.session_id === updated.session_id ? updated : item)));
      } else {
        setError(getErrorMessage(body, `Lock failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${resolvedBaseUrl}/${session.session_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = session.session_id;
        setSessions((prev) => prev.filter((item) => item.session_id !== deletedId));
        setSession(null);
        await loadSessions();
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const peers = session ? Object.values(session.presence || {}) : [];

  return (
    <section aria-labelledby="r30-f22-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f22-heading" className="text-lg font-semibold text-slate-900">
        R30-F22: R11 CRDT Multiplayer Co-Editing &amp; Presence
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic Lamport-clock LWW state merge, live peer cursor presence, and sub-25ms convergence SLA verification.
      </p>
      <form onSubmit={handleCreateSession} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f22-doc-id" className="block text-xs font-medium text-slate-700">Document ID</label>
            <input id="f22-doc-id" value={documentId} onChange={(e) => setDocumentId(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
          <div>
            <label htmlFor="f22-field-path" className="block text-xs font-medium text-slate-700">Field Path</label>
            <input id="f22-field-path" value={fieldPath} onChange={(e) => setFieldPath(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
          <div>
            <label htmlFor="f22-op-value" className="block text-xs font-medium text-slate-700">Value</label>
            <input id="f22-op-value" value={opValue} onChange={(e) => setOpValue(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Working..." : "Start CRDT Session"}
          </button>
          {(authToken || apiKey) && (
            <button type="button" onClick={() => void loadSessions()} disabled={loading} className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Refresh ({sessions.length})
            </button>
          )}
          {session && (
            <>
              <button type="button" onClick={handleApplyOp} disabled={loading} className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700">
                Apply LWW Op
              </button>
              <button type="button" onClick={handleLock} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Lock Session (v{session.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Close &amp; Archive
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {sessions.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {sessions.map((item) => (
            <button
              key={item.session_id}
              type="button"
              onClick={() => setSession(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                session?.session_id === item.session_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.document_id} ({item.status})
            </button>
          ))}
        </div>
      )}
      {session && (
        <div className="mt-4 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            Doc: {session.document_id} — <span className="font-mono">{session.status}</span> (Lamport clock: {session.lamport_clock})
          </div>
          <div className="text-xs text-slate-600">
            Ops: {session.op_count} | Convergence: {session.convergence_ms}ms ({session.convergence_sla_ok ? "SLA OK" : "SLA BREACH"}) | Active Peers: {peers.length}
          </div>
          <pre className="max-h-36 overflow-auto rounded border border-slate-200 bg-white p-2 text-xs text-slate-700">
            {JSON.stringify(session.state, null, 2)}
          </pre>
        </div>
      )}
    </section>
  );
}

export default CrdtPresencePanel;
