"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface BrandedEmailEdgePanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface ReplyEventRecord {
  id: string;
  delivery_id: string;
  tenant_id: string;
  sender_email: string;
  body_hash: string;
  dkim_verified: boolean;
  created_at: string;
}

interface EmailDeliveryRecord {
  delivery_id: string;
  tenant_id: string;
  status: string;
  version: number;
  sender_domain: string;
  recipient_email: string;
  subject: string;
  dkim_signature: string;
  dkim_valid: boolean;
  mta_sts_mode: string;
  reply_to_token: string;
  payload_hash: string;
  checksum_valid: boolean;
  degraded_fallback_used: boolean;
  enqueue_latency_ms: number;
  enqueue_sla_budget_ms: number;
  enqueue_sla_ok: boolean;
  reply_events: ReplyEventRecord[];
  created_at: string;
  updated_at: string;
}

interface InboundReplyResponse {
  delivery: EmailDeliveryRecord;
}

interface ListDeliveriesResponse {
  items?: EmailDeliveryRecord[];
}

const ROUTE_PATH = "/api/v2/rj_gamma/r25-branded-email-edge-inbound-reply-pipe";

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractList(payload: unknown): EmailDeliveryRecord[] {
  if (Array.isArray(payload)) return payload as EmailDeliveryRecord[];
  if (payload && typeof payload === "object") {
    const obj = payload as ListDeliveriesResponse;
    if (Array.isArray(obj.items)) return obj.items;
  }
  return [];
}

export function BrandedEmailEdgePanel({
  authToken,
  apiKey,
  baseUrl = "",
}: BrandedEmailEdgePanelProps) {
  const endpoint = `${baseUrl}${ROUTE_PATH}`;

  const [senderDomain, setSenderDomain] = useState("mail.example.com");
  const [recipientEmail, setRecipientEmail] = useState("recipient@example.org");
  const [subject, setSubject] = useState("Welcome to Branded Email Edge");
  const [bodyText, setBodyText] = useState("Transactional message delivered via R25 edge.");
  const [mtaStsMode, setMtaStsMode] = useState<"enforce" | "testing" | "none">("enforce");
  const [replySender, setReplySender] = useState("recipient@example.org");
  const [replyBody, setReplyBody] = useState("Thanks, received your message.");
  const [deliveries, setDeliveries] = useState<EmailDeliveryRecord[]>([]);
  const [selected, setSelected] = useState<EmailDeliveryRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean): Record<string, string> => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f26-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadDeliveries = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, {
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
      setDeliveries(list);
      if (list.length > 0) {
        setSelected((prev) => {
          if (!prev) return list[0];
          const refreshed = list.find((item) => item.delivery_id === prev.delivery_id);
          return refreshed ?? list[0];
        });
      } else {
        setSelected(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, endpoint]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadDeliveries();
    }
  }, [authToken, apiKey, loadDeliveries]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          sender_domain: senderDomain,
          recipient_email: recipientEmail,
          subject,
          body_text: bodyText,
          mta_sts_mode: mtaStsMode,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
      } else {
        const created = body as EmailDeliveryRecord;
        setSelected(created);
        setDeliveries((prev) => [
          created,
          ...prev.filter((item) => item.delivery_id !== created.delivery_id),
        ]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleMarkSent = async () => {
    if (!selected) return;
    setLoading(true);
    setError(null);
    try {
      const nextStatus = selected.status === "QUEUED" ? "SENT" : "DELIVERED";
      const res = await fetch(`${endpoint}/${selected.delivery_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: selected.version,
          status: nextStatus,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok) {
        const updated = body as EmailDeliveryRecord;
        setSelected(updated);
        setDeliveries((prev) =>
          prev.map((item) => (item.delivery_id === updated.delivery_id ? updated : item))
        );
      } else {
        setError(getErrorMessage(body, `Update failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleTestInboundReply = async () => {
    if (!selected) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${endpoint}/${selected.delivery_id}/inbound-reply`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          reply_to_token: selected.reply_to_token,
          sender_email: replySender,
          body_text: replyBody,
          dkim_signature: selected.dkim_signature,
        }),
      });
      const body: unknown = await res.json();
      if (res.ok && body && typeof body === "object" && "delivery" in body) {
        const updated = (body as InboundReplyResponse).delivery;
        setSelected(updated);
        setDeliveries((prev) =>
          prev.map((item) => (item.delivery_id === updated.delivery_id ? updated : item))
        );
      } else {
        setError(getErrorMessage(body, `Inbound reply failed (${res.status})`));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!selected) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${endpoint}/${selected.delivery_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        const deletedId = selected.delivery_id;
        setDeliveries((prev) => prev.filter((item) => item.delivery_id !== deletedId));
        setSelected(null);
        await loadDeliveries();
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
      aria-labelledby="r30-f26-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <h2 id="r30-f26-heading" className="text-lg font-semibold text-slate-900">
        R30-F26: Branded Email Edge &amp; Inbound Reply Pipe
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        HMAC-SHA256 DKIM edge signing, MTA-STS mode enforcement, signed reply-to correlation tokens,
        and &lt;120ms enqueue SLA verification.
      </p>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="f26-sender-domain" className="block text-xs font-medium text-slate-700">
              Sender Domain
            </label>
            <input
              id="f26-sender-domain"
              value={senderDomain}
              onChange={(e) => setSenderDomain(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f26-recipient" className="block text-xs font-medium text-slate-700">
              Recipient Email
            </label>
            <input
              id="f26-recipient"
              type="email"
              value={recipientEmail}
              onChange={(e) => setRecipientEmail(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f26-mta-sts" className="block text-xs font-medium text-slate-700">
              MTA-STS Mode
            </label>
            <select
              id="f26-mta-sts"
              value={mtaStsMode}
              onChange={(e) => setMtaStsMode(e.target.value as "enforce" | "testing" | "none")}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            >
              <option value="enforce">enforce</option>
              <option value="testing">testing</option>
              <option value="none">none</option>
            </select>
          </div>
        </div>
        <div>
          <label htmlFor="f26-subject" className="block text-xs font-medium text-slate-700">
            Subject
          </label>
          <input
            id="f26-subject"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="f26-body" className="block text-xs font-medium text-slate-700">
            Message Body
          </label>
          <textarea
            id="f26-body"
            rows={2}
            value={bodyText}
            onChange={(e) => setBodyText(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Working..." : "Enqueue Delivery"}
          </button>
          {(authToken || apiKey) && (
            <button
              type="button"
              onClick={() => void loadDeliveries()}
              disabled={loading}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh ({deliveries.length})
            </button>
          )}
          {selected && (
            <>
              <button
                type="button"
                onClick={handleMarkSent}
                disabled={loading}
                className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700"
              >
                Advance Status (v{selected.version})
              </button>
              <button
                type="button"
                onClick={handleTestInboundReply}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700"
              >
                Test Inbound Reply
              </button>
              <button
                type="button"
                onClick={handleDelete}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700"
              >
                Delete Delivery
              </button>
            </>
          )}
        </div>
      </form>

      {selected && (
        <div className="mt-3 grid grid-cols-1 gap-3 rounded-md border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2">
          <div>
            <label htmlFor="f26-reply-sender" className="block text-xs font-medium text-slate-700">
              Test Reply Sender
            </label>
            <input
              id="f26-reply-sender"
              type="email"
              value={replySender}
              onChange={(e) => setReplySender(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f26-reply-body" className="block text-xs font-medium text-slate-700">
              Test Reply Body
            </label>
            <input
              id="f26-reply-body"
              value={replyBody}
              onChange={(e) => setReplyBody(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {deliveries.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {deliveries.map((item) => (
            <button
              key={item.delivery_id}
              type="button"
              onClick={() => setSelected(item)}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                selected?.delivery_id === item.delivery_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.subject} ({item.status})
            </button>
          ))}
        </div>
      )}

      {selected && (
        <div className="mt-4 space-y-1 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {selected.subject} — <span className="font-mono">{selected.status}</span> (v
            {selected.version})
          </div>
          <div className="text-xs text-slate-700">
            From: {selected.sender_domain} &rarr; To: {selected.recipient_email} (MTA-STS:{" "}
            {selected.mta_sts_mode})
          </div>
          <div className="font-mono text-xs text-slate-600">
            DKIM: {selected.dkim_signature} ({selected.dkim_valid ? "VERIFIED" : "INVALID"})
          </div>
          <div className="font-mono text-xs text-slate-600">
            Reply Token: {selected.reply_to_token}
          </div>
          <div className="text-xs text-slate-600">
            Enqueue Latency: {selected.enqueue_latency_ms}ms / {selected.enqueue_sla_budget_ms}ms (
            {selected.enqueue_sla_ok ? "SLA OK" : "SLA BREACH"}) | Replies:{" "}
            {selected.reply_events.length}
          </div>
        </div>
      )}
    </section>
  );
}

export default BrandedEmailEdgePanel;
