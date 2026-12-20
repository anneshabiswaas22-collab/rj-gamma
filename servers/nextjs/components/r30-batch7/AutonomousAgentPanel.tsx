"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface AutonomousAgentPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface AgentRunItem {
  id: string;
  goal: string;
  model_profile: string;
  status: string;
  version: number;
  max_steps: number;
  steps_executed: number;
  spinup_ms: number;
}

export function AutonomousAgentPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: AutonomousAgentPanelProps) {
  const [goal, setGoal] = useState("Synthesize Q4 board deck outline and audit brand compliance");
  const [profile, setProfile] = useState<"balanced" | "fast_local" | "reasoning_pro">("balanced");
  const [items, setItems] = useState<AgentRunItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/self-optimizing-autonomous-domain-agent-v2`;

  const buildHeaders = useCallback(
    (includeJson = true, idempotencyKey?: string): Record<string, string> => {
      const h: Record<string, string> = {};
      if (includeJson) h["Content-Type"] = "application/json";
      if (authToken) h["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) h["X-API-Key"] = apiKey;
      if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
      return h;
    },
    [authToken, apiKey]
  );

  const loadRuns = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: AgentRunItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load agent runs");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const idem = `r30-f35-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          goal,
          model_profile: profile,
          max_steps: 6,
          plan_nodes: [
            { node_id: "plan", phase: "plan", depends_on: [], summary: "Decompose board deck goal" },
            { node_id: "act", phase: "act", depends_on: ["plan"], summary: "Draft slides & KPI summary" },
          ],
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      await loadRuns();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleReflect = async (id: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${id}/reflect`, {
      method: "POST",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Reflect failed: HTTP ${res.status}`);
      return;
    }
    await loadRuns();
  };

  const handlePause = async (item: AgentRunItem) => {
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({ expected_version: item.version, status: "PAUSED" }),
    });
    if (!res.ok) {
      setError(`Pause failed: HTTP ${res.status}`);
      return;
    }
    await loadRuns();
  };

  const handleDelete = async (id: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${id}`, {
      method: "DELETE",
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Delete failed: HTTP ${res.status}`);
      return;
    }
    await loadRuns();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F35 — Self-Optimizing Autonomous Domain Agent v2
          </h2>
          <p className="text-xs text-slate-500">
            Bounded Kahn-validated ReAct/plan-execute state graph with reflection passes and sub-1.5s sandbox spin-up.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadRuns()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap gap-3">
        <input
          aria-label="Agent goal"
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          className="min-w-[260px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <select
          aria-label="Model profile"
          value={profile}
          onChange={(e) =>
            setProfile(e.target.value as "balanced" | "fast_local" | "reasoning_pro")
          }
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          <option value="balanced">Balanced</option>
          <option value="fast_local">Fast Local (Ollama)</option>
          <option value="reasoning_pro">Reasoning Pro</option>
        </select>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Running..." : "Launch Agent Run"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
            <div>
              <span className="font-semibold text-slate-900">{item.goal}</span>{" "}
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                {item.model_profile} · {item.status} · v{item.version} · steps {item.steps_executed}/{item.max_steps}
              </span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleReflect(item.id)}
                className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
              >
                Reflect
              </button>
              <button
                type="button"
                onClick={() => void handlePause(item)}
                className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
              >
                Pause
              </button>
              <button
                type="button"
                onClick={() => void handleDelete(item.id)}
                className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
              >
                Delete
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
