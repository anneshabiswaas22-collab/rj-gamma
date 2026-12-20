"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";

export type PolicyAction = "allow" | "deny" | "lock_slide";

export interface PolicyRuleNodeItem {
  rule_id: string;
  depends_on: string[];
  action: PolicyAction;
}

export interface MultiplayerSessionItem {
  session_id: string;
  tenant_id: string;
  deck_id: string;
  status: string;
  version: number;
  policy_order: string[];
  effective_actions: Record<string, PolicyAction | string>;
  policy_dag: PolicyRuleNodeItem[];
  crdt_ops_count: number;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  latency_ms: number;
  audit_verified?: boolean;
  updated_at: string;
}

export interface AuditVerificationResult {
  session_id: string;
  tenant_id: string;
  valid: boolean;
  entries_checked: number;
  head_checksum: string;
  signed_proof_valid: boolean;
  failure_reason?: string | null;
  degraded_fallback_used?: boolean;
  latency_ms: number;
}

export interface MultiplayerCoEditingPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ApiErrorBody {
  message?: string;
  code?: string;
}

interface ListSessionsResponse {
  items?: MultiplayerSessionItem[];
  count?: number;
  tenant_id?: string;
}

const ENDPOINT_SLUG = "/api/v2/rj_gamma/r11-multiplayer-live-deck-co-editing";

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
    headers["Idempotency-Key"] = `r30-f05-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  }
  return headers;
}

function truncateChecksum(checksum: string): string {
  if (!checksum) {
    return "n/a";
  }
  return checksum.length > 14 ? `${checksum.slice(0, 14)}...` : checksum;
}

export function MultiplayerCoEditingPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: MultiplayerCoEditingPanelProps): React.ReactElement {
  const [sessions, setSessions] = useState<MultiplayerSessionItem[]>([]);
  const [verifications, setVerifications] = useState<Record<string, AuditVerificationResult>>({});
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create form state matching SessionCreateRequest
  const [deckId, setDeckId] = useState<string>("");
  const [ruleId, setRuleId] = useState<string>("allow_edit");
  const [ruleAction, setRuleAction] = useState<PolicyAction>("allow");

  const loadSessions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to load multiplayer sessions (HTTP ${res.status})`);
      }
      const data = (await res.json()) as ListSessionsResponse;
      setSessions(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load multiplayer sessions");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, baseUrl]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  const anyDegraded = useMemo(
    () => sessions.some((s) => s.degraded_fallback_used),
    [sessions],
  );

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedDeck = deckId.trim();
    const trimmedRule = ruleId.trim();
    if (!trimmedDeck || !trimmedRule) {
      setError("Deck ID and initial policy rule ID are required.");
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
          deck_id: trimmedDeck,
          policy_dag: [
            {
              rule_id: trimmedRule,
              depends_on: [],
              action: ruleAction,
            },
          ],
          crdt_ops: [
            {
              op: "init",
              slide_index: 1,
              timestamp: new Date().toISOString(),
            },
          ],
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Failed to create session (HTTP ${res.status})`);
      }
      const created = (await res.json()) as MultiplayerSessionItem;
      setDeckId("");
      setNotice(`Created session ${created.session_id} for deck "${created.deck_id}" (v${created.version}).`);
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create multiplayer session");
    } finally {
      setSubmitting(false);
    }
  };

  const handleEditOp = async (session: MultiplayerSessionItem) => {
    setBusyId(session.session_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${session.session_id}/edit`, {
        method: "PATCH",
        headers: buildHeaders(authToken, apiKey),
        body: JSON.stringify({
          expected_version: session.version,
          crdt_op: {
            op: "update_slide",
            slide_index: 1,
            seq: session.crdt_ops_count + 1,
            timestamp: new Date().toISOString(),
          },
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Edit op failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as MultiplayerSessionItem;
      setNotice(`Applied CRDT op to ${updated.session_id} (v${updated.version}, ${updated.crdt_ops_count} ops).`);
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply CRDT edit");
    } finally {
      setBusyId(null);
    }
  };

  const handleVerify = async (session: MultiplayerSessionItem) => {
    setBusyId(session.session_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${session.session_id}/verify`, {
        method: "GET",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Verification failed (HTTP ${res.status})`);
      }
      const report = (await res.json()) as AuditVerificationResult;
      setVerifications((prev) => ({ ...prev, [session.session_id]: report }));
      setNotice(
        `Audit chain for ${session.session_id}: ${report.valid ? "VERIFIED" : "INVALID"} (${report.entries_checked} entries).`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to verify audit chain");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (session: MultiplayerSessionItem) => {
    setBusyId(session.session_id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${baseUrl}${ENDPOINT_SLUG}/${session.session_id}`, {
        method: "DELETE",
        headers: buildHeaders(authToken, apiKey),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as ApiErrorBody;
        throw new Error(body.message || `Delete failed (HTTP ${res.status})`);
      }
      setVerifications((prev) => {
        const next = { ...prev };
        delete next[session.session_id];
        return next;
      });
      setNotice(`Deleted multiplayer session ${session.session_id}.`);
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete session");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      role="region"
      aria-label="Multiplayer Live Deck Co-Editing"
      aria-busy={loading || submitting}
      className="rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-sm"
    >
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            Multiplayer Live Deck Co-Editing (R30-F05)
          </h2>
          <p className="text-xs text-slate-500">
            Policy DAG enforcement and HMAC-SHA256 CRDT audit verification.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span
            aria-label="Active session count"
            className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700"
          >
            {sessions.length} {sessions.length === 1 ? "session" : "sessions"}
          </span>
          <button
            type="button"
            onClick={() => void loadSessions()}
            disabled={loading}
            aria-label="Refresh multiplayer sessions"
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </header>

      <form
        onSubmit={(e) => void handleCreate(e)}
        aria-label="Create multiplayer co-editing session"
        className="mb-5 grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-3"
      >
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Deck ID
          <input
            type="text"
            required
            maxLength={128}
            value={deckId}
            onChange={(e) => setDeckId(e.target.value)}
            placeholder="deck_board_q4"
            aria-label="Deck ID"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Initial Policy Rule ID
          <input
            type="text"
            required
            maxLength={128}
            value={ruleId}
            onChange={(e) => setRuleId(e.target.value)}
            aria-label="Initial policy rule ID"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
          Policy Action
          <select
            value={ruleAction}
            onChange={(e) => setRuleAction(e.target.value as PolicyAction)}
            aria-label="Policy action"
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
          >
            <option value="allow">allow</option>
            <option value="deny">deny</option>
            <option value="lock_slide">lock_slide</option>
          </select>
        </label>

        <div className="sm:col-span-3">
          <button
            type="submit"
            disabled={submitting}
            aria-label="Create multiplayer session"
            className="rounded-md bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {submitting ? "Creating..." : "Create Session"}
          </button>
        </div>
      </form>

      {anyDegraded && (
        <div
          role="status"
          aria-live="polite"
          className="mb-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"
        >
          Degraded read-only fallback is active for this tenant. Live CRDT writes are paused while
          session snapshots remain readable.
        </div>
      )}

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

      {loading && sessions.length === 0 && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-md border border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600"
        >
          Loading active multiplayer co-editing sessions...
        </div>
      )}

      {!loading && sessions.length === 0 && (
        <div
          role="status"
          className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600"
        >
          No active multiplayer co-editing sessions for this tenant.
        </div>
      )}

      {sessions.length > 0 && (
        <ul className="space-y-3" aria-label="Active multiplayer sessions">
          {sessions.map((session) => {
            const isBusy = busyId === session.session_id;
            const verification = verifications[session.session_id];
            const dagHealthy = session.policy_order.length === session.policy_dag.length;
            const auditState = verification
              ? verification.valid
                ? "verified"
                : "tampered"
              : session.audit_verified === false
                ? "tampered"
                : session.audit_verified === true
                  ? "verified"
                  : "chained";

            return (
              <li
                key={session.session_id}
                className="rounded-lg border border-slate-200 p-3.5 transition-colors hover:border-slate-300"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-slate-900">
                        Deck: {session.deck_id}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-700">
                        v{session.version}
                      </span>
                      <span className="rounded bg-blue-50 px-1.5 py-0.5 text-xs font-medium text-blue-800">
                        {session.status}
                      </span>
                    </div>
                    <p className="mt-0.5 font-mono text-xs text-slate-500">
                      {session.session_id} · {session.crdt_ops_count} CRDT ops ·{" "}
                      {session.latency_ms.toFixed(1)} ms
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      aria-label={`Policy DAG status: ${dagHealthy ? "Acyclic" : "Invalid"}`}
                      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                        dagHealthy
                          ? "bg-emerald-50 text-emerald-800"
                          : "bg-red-50 text-red-800"
                      }`}
                    >
                      DAG: {dagHealthy ? `${session.policy_order.length} rules` : "Invalid"}
                    </span>

                    <span
                      aria-label={`Audit chain status: ${auditState}`}
                      className={`rounded-full px-2 py-0.5 font-mono text-xs font-medium ${
                        auditState === "tampered"
                          ? "bg-red-100 text-red-800"
                          : "bg-indigo-50 text-indigo-800"
                      }`}
                    >
                      HMAC {auditState}: {truncateChecksum(session.audit_checksum)}
                    </span>
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleEditOp(session)}
                    aria-label={`Apply CRDT edit to ${session.session_id}`}
                    className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                  >
                    Apply Edit (PATCH)
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleVerify(session)}
                    aria-label={`Verify audit chain for ${session.session_id}`}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Verify Audit Chain
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDelete(session)}
                    aria-label={`Delete session ${session.session_id}`}
                    className="rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>

                {verification && (
                  <p className="mt-2 font-mono text-[11px] text-slate-600">
                    Verified {verification.entries_checked} entries · signed_proof_valid:{" "}
                    {String(verification.signed_proof_valid)} · latency:{" "}
                    {verification.latency_ms.toFixed(1)} ms
                  </p>
                )}

                {session.policy_order.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Evaluated policy order">
                    {session.policy_order.map((ruleIdKey) => (
                      <span
                        key={ruleIdKey}
                        className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700"
                      >
                        {ruleIdKey}: {session.effective_actions[ruleIdKey] ?? "allow"}
                      </span>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export default MultiplayerCoEditingPanel;
