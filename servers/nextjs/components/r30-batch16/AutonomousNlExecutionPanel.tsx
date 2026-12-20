"use client";

import React, { useCallback, useEffect, useState } from "react";

interface Props {
  authToken: string;
  apiKey: string;
}

interface NlPlanItem {
  id: string;
  prompt_summary: string;
  risk_tier: string;
  hitl_approved: boolean;
  step_count: number;
  status: string;
  version: number;
}

const API_BASE = "/api/v2/r30-f80/autonomous-nl-execution";

export function AutonomousNlExecutionPanel({ authToken, apiKey }: Props) {
  const [items, setItems] = useState<NlPlanItem[]>([]);
  const [promptSummary, setPromptSummary] = useState("Refresh Q4 ARR slide and export executive PPTX");
  const [riskTier, setRiskTier] = useState("low");
  const [hitlApproved, setHitlApproved] = useState(false);
  const [actionType, setActionType] = useState("patch_slide");
  const [targetResource, setTargetResource] = useState("deck-q4/slide-3");
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);

  const authHeaders = useCallback((): Record<string, string> => {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (authToken.trim()) h.Authorization = `Bearer ${authToken.trim()}`;
    if (apiKey.trim()) h["X-API-Key"] = apiKey.trim();
    return h;
  }, [authToken, apiKey]);

  const loadItems = useCallback(async () => {
    if (!authToken.trim() && !apiKey.trim()) return;
    setLoading(true);
    try {
      const res = await fetch(API_BASE, { headers: authHeaders() });
      if (!res.ok) {
        setStatusMsg(`Load failed (${res.status})`);
        return;
      }
      const data = await res.json();
      setItems(data.items ?? []);
      setStatusMsg(`Loaded ${data.count ?? 0} NL execution plan(s).`);
    } catch {
      setStatusMsg("Network error loading NL execution plans.");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authHeaders, authToken]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setStatusMsg("");
    try {
      const res = await fetch(API_BASE, {
        method: "POST",
        headers: { ...authHeaders(), "Idempotency-Key": `ui-f80-${Date.now()}` },
        body: JSON.stringify({
          prompt_summary: promptSummary,
          risk_tier: riskTier,
          hitl_approved: hitlApproved,
          steps: [{ action_type: actionType, target_resource: targetResource }],
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setStatusMsg(`Create failed (${res.status}): ${err.detail ?? "error"}`);
        return;
      }
      setStatusMsg("NL execution plan created.");
      await loadItems();
    } finally {
      setLoading(false);
    }
  }

  async function handleDelete(id: string) {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/${id}`, { method: "DELETE", headers: authHeaders() });
      setStatusMsg(res.ok ? `Deleted ${id}.` : `Delete failed (${res.status}).`);
      await loadItems();
    } finally {
      setLoading(false);
    }
  }

  return (
    <section aria-labelledby="r30-f80-heading" className="rounded-lg border p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h2 id="r30-f80-heading" className="text-lg font-semibold">
            R30-F80: Autonomous Natural-Language AI Execution Engine
          </h2>
          <p className="text-xs text-gray-600">
            Compile natural-language deck directives into encrypted DAG execution plans with HITL risk guardrails.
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

      <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <label className="text-xs font-medium md:col-span-2">
          Prompt Summary
          <input
            value={promptSummary}
            onChange={(e) => setPromptSummary(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs font-medium">
          Risk Tier
          <select
            value={riskTier}
            onChange={(e) => setRiskTier(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="low">low</option>
            <option value="medium">medium</option>
            <option value="high">high</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Action Type
          <select
            value={actionType}
            onChange={(e) => setActionType(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            <option value="patch_slide">patch_slide</option>
            <option value="query_bi">query_bi</option>
            <option value="export_pptx">export_pptx</option>
            <option value="send_external">send_external</option>
          </select>
        </label>
        <label className="text-xs font-medium">
          Target Resource
          <input
            value={targetResource}
            onChange={(e) => setTargetResource(e.target.value)}
            required
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="flex items-center gap-2 pt-5 text-xs font-medium">
          <input
            type="checkbox"
            checked={hitlApproved}
            onChange={(e) => setHitlApproved(e.target.checked)}
          />
          HITL Approved
        </label>
        <div className="md:col-span-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-black px-4 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          >
            Create Execution Plan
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
              <span className="font-semibold">{item.prompt_summary}</span> [{item.status}] — risk{" "}
              {item.risk_tier}, steps {item.step_count}, v{item.version}
            </div>
            <button
              type="button"
              onClick={() => handleDelete(item.id)}
              className="rounded border border-red-300 px-2 py-0.5 text-red-700 hover:bg-red-50"
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
