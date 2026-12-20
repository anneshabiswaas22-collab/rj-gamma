"use client";

import React, { useCallback, useEffect, useState } from "react";

export type WebDeckPanelStatus =
  | "DRAFT"
  | "PUBLISHED"
  | "ARCHIVED"
  | "DEGRADED_FALLBACK";

export interface WebDeckSlideAnalytics {
  slide_index: number;
  slide_title: string;
  views: number;
  unique_viewers: number;
  avg_dwell_ms: number;
  cta_clicks: number;
}

export interface WebDeckAnalyticsSummary {
  slide_count: number;
  total_views: number;
  unique_viewers: number;
  total_cta_clicks: number;
  avg_dwell_ms: number;
  completion_rate_pct: number;
}

export interface WebDeckDeliverySummary {
  delivery_id: string;
  delivery_key: string;
  target_url: string;
  event_type: string;
  status: string;
  attempt_count: number;
  next_retry_at: string | null;
  retry_delay_seconds: number;
  circuit_open: boolean;
  replayed: boolean;
  last_error: string | null;
  created_at: string;
}

export interface InteractiveWebDeckItem {
  deck_id: string;
  resource_id: string;
  tenant_id: string;
  title: string;
  slug: string;
  presentation_id: string;
  webhook_url: string | null;
  status: WebDeckPanelStatus;
  version: number;
  audit_checksum: string;
  degraded_fallback_used: boolean;
  require_passcode: boolean;
  allow_downloads: boolean;
  slides: WebDeckSlideAnalytics[];
  analytics: WebDeckAnalyticsSummary;
  deliveries: WebDeckDeliverySummary[];
  delivery_count: number;
  created_at: string;
  updated_at: string;
}

export interface InteractiveWebDeckPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
  initialItems?: InteractiveWebDeckItem[];
  onDeckSelected?: (deck: InteractiveWebDeckItem) => void;
}

const DEFAULT_API_BASE = "/api/v2/rj_gamma/interactive-web-deck-viewer-analytics";

const STATUS_BADGE_CLASS: Record<WebDeckPanelStatus, string> = {
  DRAFT: "bg-slate-100 text-slate-700 border-slate-300",
  PUBLISHED: "bg-emerald-50 text-emerald-700 border-emerald-300",
  ARCHIVED: "bg-amber-50 text-amber-800 border-amber-300",
  DEGRADED_FALLBACK: "bg-rose-50 text-rose-700 border-rose-300",
};

function createClientIdempotencyKey(prefix: string): string {
  const randomPart =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  return `${prefix}-${randomPart}`;
}

export function InteractiveWebDeckPanel({
  apiBaseUrl = DEFAULT_API_BASE,
  authToken,
  apiKey,
  initialItems = [],
  onDeckSelected,
}: InteractiveWebDeckPanelProps) {
  const [items, setItems] = useState<InteractiveWebDeckItem[]>(initialItems);
  const [selectedId, setSelectedId] = useState<string | null>(
    initialItems[0]?.deck_id ?? null,
  );
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  // Create form state
  const [title, setTitle] = useState<string>("");
  const [slug, setSlug] = useState<string>("");
  const [presentationId, setPresentationId] = useState<string>("");
  const [webhookUrl, setWebhookUrl] = useState<string>("");

  // Dispatch form state
  const [dispatchUrl, setDispatchUrl] = useState<string>("");
  const [viewerSessionId, setViewerSessionId] = useState<string>("viewer-session-01");
  const [slideIndex, setSlideIndex] = useState<number>(0);
  const [dwellMs, setDwellMs] = useState<number>(4500);

  const buildHeaders = useCallback(
    (extra?: Record<string, string>): Record<string, string> => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...extra,
      };
      if (authToken) {
        headers.Authorization = `Bearer ${authToken}`;
    if (apiKey) { headers["X-API-Key"] = apiKey; }
      }
      return headers;
    },
    [authToken, apiKey],
  );

  const refreshDecks = useCallback(async () => {
    setLoading(true);
    setErrorMessage(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: "GET",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => null)) as { message?: string } | null;
        throw new Error(body?.message ?? `Failed to load web decks (${res.status})`);
      }
      const data = (await res.json()) as { items?: InteractiveWebDeckItem[] };
      const fetched = Array.isArray(data.items) ? data.items : [];
      setItems(fetched);
      if (fetched.length > 0 && !selectedId) {
        setSelectedId(fetched[0].deck_id);
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Unable to load web decks.");
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, buildHeaders, selectedId]);

  useEffect(() => {
    if (initialItems.length === 0) {
      void refreshDecks();
    }
  }, [initialItems.length, refreshDecks]);

  const selectedDeck = items.find((item) => item.deck_id === selectedId) ?? null;

  const handleSelectDeck = (deck: InteractiveWebDeckItem) => {
    setSelectedId(deck.deck_id);
    setDispatchUrl(deck.webhook_url ?? "");
    onDeckSelected?.(deck);
  };

  const handleCreateDeck = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setErrorMessage(null);
    setStatusMessage(null);

    try {
      const normalizedSlug = slug
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9\-_]+/g, "-")
        .replace(/^-+|-+$/g, "");

      const payload: Record<string, unknown> = {
        title: title.trim(),
        slug: normalizedSlug || "web-deck",
        presentation_id: presentationId.trim() || "pres-default",
        target_status: "PUBLISHED",
        slides: [
          {
            slide_index: 0,
            slide_title: "Cover Slide",
            views: 0,
            unique_viewers: 0,
            avg_dwell_ms: 0,
            cta_clicks: 0,
          },
        ],
      };
      if (webhookUrl.trim()) {
        payload.webhook_url = webhookUrl.trim();
      }

      const res = await fetch(apiBaseUrl, {
        method: "POST",
        headers: buildHeaders({
          "Idempotency-Key": createClientIdempotencyKey("f07-create"),
        }),
        credentials: "include",
        body: JSON.stringify(payload),
      });
      const body = (await res.json().catch(() => null)) as
        | (InteractiveWebDeckItem & { message?: string })
        | null;
      if (!res.ok || !body) {
        throw new Error(body?.message ?? `Failed to create web deck (${res.status})`);
      }

      setItems((prev) => [body, ...prev.filter((d) => d.deck_id !== body.deck_id)]);
      setSelectedId(body.deck_id);
      setDispatchUrl(body.webhook_url ?? "");
      setTitle("");
      setSlug("");
      setPresentationId("");
      setWebhookUrl("");
      setStatusMessage(`Published interactive deck "${body.title}".`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to create web deck.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDispatchEvent = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedDeck) return;

    setSubmitting(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const payload: Record<string, unknown> = {
        viewer_session_id: viewerSessionId.trim() || "viewer-session-01",
        slide_index: Number.isFinite(slideIndex) ? Math.max(0, slideIndex) : 0,
        dwell_ms: Number.isFinite(dwellMs) ? Math.max(0, dwellMs) : 0,
        interaction_type: "slide_view",
      };
      if (dispatchUrl.trim()) {
        payload.target_url = dispatchUrl.trim();
      }

      const res = await fetch(`${apiBaseUrl}/${selectedDeck.deck_id}/dispatch`, {
        method: "POST",
        headers: buildHeaders({
          "Idempotency-Key": createClientIdempotencyKey("f07-dispatch"),
        }),
        credentials: "include",
        body: JSON.stringify(payload),
      });
      const body = (await res.json().catch(() => null)) as
        | (WebDeckDeliverySummary & { message?: string })
        | null;
      if (!res.ok && res.status !== 202) {
        throw new Error(body?.message ?? `Webhook dispatch failed (${res.status})`);
      }

      setStatusMessage(
        `CloudEvent ${body?.status ?? "QUEUED"} (attempt ${body?.attempt_count ?? 1}).`,
      );
      await refreshDecks();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to dispatch webhook.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteDeck = async (deckId: string) => {
    setSubmitting(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${deckId}`, {
        method: "DELETE",
        headers: buildHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => null)) as { message?: string } | null;
        throw new Error(body?.message ?? `Delete failed (${res.status})`);
      }
      setItems((prev) => prev.filter((item) => item.deck_id !== deckId));
      if (selectedId === deckId) {
        setSelectedId(null);
      }
      setStatusMessage("Deleted web deck and purged delivery history.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to delete web deck.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section
      aria-label="Interactive Web Deck & Viewer Analytics"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            Interactive Web Deck &amp; Viewer Analytics
          </h2>
          <p className="text-sm text-slate-500">
            Publish interactive shareable decks and dispatch SSRF-validated CloudEvents 1.0 telemetry webhooks.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void refreshDecks()}
          disabled={loading}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </header>

      {errorMessage ? (
        <div
          role="alert"
          className="mb-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-700"
        >
          {errorMessage}
        </div>
      ) : null}

      {statusMessage ? (
        <div
          role="status"
          className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-700"
        >
          {statusMessage}
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-5">
          <form
            onSubmit={(e) => void handleCreateDeck(e)}
            className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4"
          >
            <h3 className="text-sm font-semibold text-slate-800">Publish Web Deck</h3>
            <div>
              <label htmlFor="f07-title" className="block text-xs font-medium text-slate-600">
                Deck Title
              </label>
              <input
                id="f07-title"
                type="text"
                required
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Q4 Product Launch Deck"
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="f07-slug" className="block text-xs font-medium text-slate-600">
                  Slug
                </label>
                <input
                  id="f07-slug"
                  type="text"
                  required
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  placeholder="q4-launch-deck"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="f07-pres" className="block text-xs font-medium text-slate-600">
                  Presentation ID
                </label>
                <input
                  id="f07-pres"
                  type="text"
                  required
                  value={presentationId}
                  onChange={(e) => setPresentationId(e.target.value)}
                  placeholder="pres-2026-q4"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
            </div>
            <div>
              <label htmlFor="f07-webhook" className="block text-xs font-medium text-slate-600">
                Analytics Webhook URL (HTTPS only)
              </label>
              <input
                id="f07-webhook"
                type="url"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                placeholder="https://analytics.example.com/cloudevents"
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {submitting ? "Publishing..." : "Create Web Deck"}
            </button>
          </form>

          <div className="space-y-2">
            <h3 className="text-sm font-semibold text-slate-800">
              Published Decks ({items.length})
            </h3>
            {items.length === 0 ? (
              <p className="rounded-lg border border-dashed border-slate-200 p-4 text-center text-sm text-slate-500">
                No interactive web decks yet.
              </p>
            ) : (
              <ul className="space-y-2">
                {items.map((deck) => {
                  const isSelected = deck.deck_id === selectedId;
                  return (
                    <li
                      key={deck.deck_id}
                      className={`rounded-lg border p-3 transition ${
                        isSelected
                          ? "border-slate-900 bg-slate-50"
                          : "border-slate-200 bg-white hover:border-slate-300"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => handleSelectDeck(deck)}
                          className="text-left"
                        >
                          <div className="text-sm font-semibold text-slate-900">{deck.title}</div>
                          <div className="text-xs text-slate-500">
                            /{deck.slug} &middot; v{deck.version} &middot;{" "}
                            {deck.analytics.total_views} views
                          </div>
                        </button>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                            STATUS_BADGE_CLASS[deck.status]
                          }`}
                        >
                          {deck.status}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>

        <div className="lg:col-span-7">
          {selectedDeck ? (
            <div className="space-y-5 rounded-lg border border-slate-200 p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900">{selectedDeck.title}</h3>
                  <p className="text-xs text-slate-500">
                    ID: {selectedDeck.deck_id} &middot; Checksum:{" "}
                    <span className="font-mono">{selectedDeck.audit_checksum.slice(0, 12)}</span>
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleDeleteDeck(selectedDeck.deck_id)}
                  disabled={submitting}
                  className="rounded-md border border-rose-200 px-3 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                >
                  Delete Deck
                </button>
              </div>

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">Total Views</div>
                  <div className="text-lg font-semibold text-slate-900">
                    {selectedDeck.analytics.total_views}
                  </div>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">Unique Viewers</div>
                  <div className="text-lg font-semibold text-slate-900">
                    {selectedDeck.analytics.unique_viewers}
                  </div>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">Avg Dwell</div>
                  <div className="text-lg font-semibold text-slate-900">
                    {selectedDeck.analytics.avg_dwell_ms} ms
                  </div>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">Completion</div>
                  <div className="text-lg font-semibold text-slate-900">
                    {selectedDeck.analytics.completion_rate_pct}%
                  </div>
                </div>
              </div>

              <form
                onSubmit={(e) => void handleDispatchEvent(e)}
                className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4"
              >
                <h4 className="text-sm font-semibold text-slate-800">
                  Dispatch CloudEvents 1.0 Analytics Webhook
                </h4>
                <div className="grid gap-3 sm:grid-cols-3">
                  <div>
                    <label
                      htmlFor="f07-viewer-session"
                      className="block text-xs font-medium text-slate-600"
                    >
                      Viewer Session
                    </label>
                    <input
                      id="f07-viewer-session"
                      type="text"
                      value={viewerSessionId}
                      onChange={(e) => setViewerSessionId(e.target.value)}
                      className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="f07-slide-idx"
                      className="block text-xs font-medium text-slate-600"
                    >
                      Slide Index
                    </label>
                    <input
                      id="f07-slide-idx"
                      type="number"
                      min={0}
                      value={slideIndex}
                      onChange={(e) => setSlideIndex(Number(e.target.value))}
                      className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="f07-dwell-ms"
                      className="block text-xs font-medium text-slate-600"
                    >
                      Dwell (ms)
                    </label>
                    <input
                      id="f07-dwell-ms"
                      type="number"
                      min={0}
                      value={dwellMs}
                      onChange={(e) => setDwellMs(Number(e.target.value))}
                      className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label
                    htmlFor="f07-dispatch-url"
                    className="block text-xs font-medium text-slate-600"
                  >
                    Target Webhook URL (optional override)
                  </label>
                  <input
                    id="f07-dispatch-url"
                    type="url"
                    value={dispatchUrl}
                    onChange={(e) => setDispatchUrl(e.target.value)}
                    placeholder="https://analytics.example.com/cloudevents"
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                  />
                </div>
                <button
                  type="submit"
                  disabled={submitting}
                  className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {submitting ? "Dispatching..." : "Dispatch Analytics Event"}
                </button>
              </form>

              <div>
                <h4 className="mb-2 text-sm font-semibold text-slate-800">
                  Durable Delivery Queue ({selectedDeck.deliveries.length})
                </h4>
                {selectedDeck.deliveries.length === 0 ? (
                  <p className="text-xs text-slate-500">No webhook deliveries queued yet.</p>
                ) : (
                  <ul className="space-y-2">
                    {selectedDeck.deliveries.map((dlv) => (
                      <li
                        key={dlv.delivery_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 px-3 py-2 text-xs"
                      >
                        <div>
                          <div className="font-mono font-medium text-slate-800">
                            {dlv.delivery_key}
                          </div>
                          <div className="text-slate-500">{dlv.target_url}</div>
                        </div>
                        <div className="text-right">
                          <span className="font-semibold text-slate-800">{dlv.status}</span>
                          <div className="text-slate-500">
                            Attempts: {dlv.attempt_count}
                            {dlv.circuit_open ? " · Circuit Open" : ""}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : (
            <div className="flex h-full min-h-[240px] items-center justify-center rounded-lg border border-dashed border-slate-200 p-6 text-sm text-slate-500">
              Select a web deck to inspect viewer analytics and webhook deliveries.
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

export default InteractiveWebDeckPanel;
