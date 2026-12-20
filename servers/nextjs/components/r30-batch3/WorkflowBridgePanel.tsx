"use client";

import React, { useCallback, useState } from "react";

export interface WorkflowBridgePanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface BridgeDeliveryEntry {
  id: string;
  delivery_seq: number;
  attempt_count: number;
  next_retry_at: string | null;
  dlq_reason: string | null;
  created_at: string;
  cloudevent: {
    specversion: string;
    id: string;
    type: string;
    source: string;
    subject: string;
    time: string;
  };
}

interface OutboxRecordResult {
  resource_id: string;
  tenant_id: string;
  status: string;
  version: number;
  workflow_id: string;
  target_url: string;
  audit_checksum: string;
  checksum_valid: boolean;
  delivery_count: number;
  attempt_count: number;
  next_retry_at: string | null;
  dlq_reason: string | null;
  enqueue_overhead_ms?: number;
  sla_within_50ms_enqueue?: boolean;
  max_attempts?: number;
  bridges: BridgeDeliveryEntry[];
}

export function WorkflowBridgePanel({
  apiBaseUrl = "/api/v2/rj_gamma/r03-cloudevents-durable-workflow-bridge",
  authToken,
  apiKey,
}: WorkflowBridgePanelProps) {
  const [workflowId, setWorkflowId] = useState("wf_deck_publish_pipeline");
  const [targetUrl, setTargetUrl] = useState("https://hooks.example.com/cloudevents/workflow");
  const [maxAttempts, setMaxAttempts] = useState(3);
  const [eventDataRaw, setEventDataRaw] = useState('{"stage":"publish","priority":"high"}');
  const [record, setRecord] = useState<OutboxRecordResult | null>(null);
  const [outboxList, setOutboxList] = useState<OutboxRecordResult[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdempotency: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdempotency) {
        headers["Idempotency-Key"] = `f13-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const refreshList = useCallback(async () => {
    const res = await fetch(apiBaseUrl, {
      method: "GET",
      credentials: "include",
      headers: buildHeaders(false),
    });
    if (res.ok) {
      const data = await res.json();
      setOutboxList((data.items || []) as OutboxRecordResult[]);
    }
  }, [apiBaseUrl, buildHeaders]);

  const handleEnqueue = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      let parsedData: Record<string, unknown> = {};
      try {
        parsedData = JSON.parse(eventDataRaw) as Record<string, unknown>;
      } catch {
        setError("Event data must be valid JSON.");
        setLoading(false);
        return;
      }

      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          workflow_id: workflowId,
          target_url: targetUrl,
          max_attempts: maxAttempts,
          event_data: parsedData,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(body.message || `Enqueue failed (${res.status})`);
      } else {
        setRecord(body as OutboxRecordResult);
        await refreshList();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handlePoll = async (simulateFailure: boolean) => {
    if (!record) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${record.resource_id}/poll`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          simulate_failure: simulateFailure,
          failure_reason: simulateFailure ? "simulated_downstream_503" : null,
        }),
      });
      const body = await res.json();
      if (res.ok) {
        setRecord(body as OutboxRecordResult);
        await refreshList();
      } else {
        setError(body.message || `Poll failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!record) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${record.resource_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setRecord(null);
        await refreshList();
      } else {
        const body = await res.json().catch(() => ({}));
        setError(body.message || `Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f13-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 id="r30-f13-heading" className="text-lg font-semibold text-slate-900">
            R30-F13: CloudEvents &amp; Durable Workflow Bridge
          </h2>
          <p className="text-sm text-slate-600">
            Transactional outbox polling with CloudEvents 1.0 envelopes, SSRF guard, deterministic backoff, and DLQ promotion.
          </p>
        </div>
        <button
          type="button"
          onClick={refreshList}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh Outbox
        </button>
      </div>

      <form onSubmit={handleEnqueue} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f13-workflow-id" className="block text-xs font-medium text-slate-700">
              Workflow ID
            </label>
            <input
              id="f13-workflow-id"
              type="text"
              value={workflowId}
              onChange={(e) => setWorkflowId(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
              required
            />
          </div>
          <div>
            <label htmlFor="f13-target-url" className="block text-xs font-medium text-slate-700">
              Target URL (HTTPS only)
            </label>
            <input
              id="f13-target-url"
              type="url"
              value={targetUrl}
              onChange={(e) => setTargetUrl(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
              required
            />
          </div>
          <div>
            <label htmlFor="f13-max-attempts" className="block text-xs font-medium text-slate-700">
              Max Attempts
            </label>
            <input
              id="f13-max-attempts"
              type="number"
              min={1}
              max={10}
              value={maxAttempts}
              onChange={(e) => setMaxAttempts(Number(e.target.value))}
              className="mt-1 w-full rounded-md border border-slate-300 p-2 text-sm text-slate-900"
            />
          </div>
        </div>
        <div>
          <label htmlFor="f13-event-data" className="block text-xs font-medium text-slate-700">
            CloudEvent Data (JSON)
          </label>
          <textarea
            id="f13-event-data"
            rows={2}
            value={eventDataRaw}
            onChange={(e) => setEventDataRaw(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 p-2 font-mono text-xs text-slate-900"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Enqueuing..." : "Enqueue Outbox Event"}
          </button>
          {record && (
            <>
              <button
                type="button"
                onClick={() => handlePoll(false)}
                disabled={loading || record.status === "DELIVERED" || record.status === "DLQ"}
                className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
              >
                Poll &amp; Deliver
              </button>
              <button
                type="button"
                onClick={() => handlePoll(true)}
                disabled={loading || record.status === "DELIVERED" || record.status === "DLQ"}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700 hover:bg-amber-50 disabled:opacity-50"
              >
                Simulate Failure
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50"
              >
                Delete (Cascade)
              </button>
            </>
          )}
        </div>
      </form>

      {error && (
        <div role="alert" className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
          {error}
        </div>
      )}

      {record && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            Outbox <span className="font-mono">{record.resource_id}</span> — Status:{" "}
            <span className="font-semibold">{record.status}</span> (v{record.version})
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Workflow: {record.workflow_id} | Attempts: {record.attempt_count}/{record.max_attempts ?? 3} | Deliveries:{" "}
            {record.delivery_count} | Seal Valid: {record.checksum_valid ? "yes" : "no"}
            {record.enqueue_overhead_ms !== undefined ? ` | Enqueue: ${record.enqueue_overhead_ms}ms` : ""}
          </div>
          {record.next_retry_at && (
            <div className="mt-1 text-xs text-amber-700">Next Retry At: {record.next_retry_at}</div>
          )}
          {record.dlq_reason && (
            <div className="mt-1 text-xs font-medium text-rose-700">DLQ Reason: {record.dlq_reason}</div>
          )}
        </div>
      )}

      {outboxList.length > 0 && (
        <div className="mt-4 text-xs text-slate-600">
          Tracked outbox entries: {outboxList.length}
        </div>
      )}
    </section>
  );
}

export default WorkflowBridgePanel;
