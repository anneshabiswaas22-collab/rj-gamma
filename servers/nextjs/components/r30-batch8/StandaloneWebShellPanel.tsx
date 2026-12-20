"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface StandaloneWebShellPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

type WebRoute = "/decks" | "/editor/:id" | "/present/:id" | "/brands" | "/library";

interface OnboardingStepItem {
  id: string;
  step_key: string;
  completed: boolean;
  created_at: string;
}

interface CommandPaletteEntry {
  command_id: string;
  title: string;
  route: string;
  shortcut: string;
  min_role: string;
  category: string;
}

interface WebShellItem {
  id: string;
  workspace_name: string;
  active_route: string;
  dtcg_theme_version: string;
  status: string;
  version: number;
  onboarding_completed_pct: number;
  wcag_aa_verified: boolean;
  onboarding_steps: OnboardingStepItem[];
}

const ROUTE_OPTIONS: readonly WebRoute[] = [
  "/decks",
  "/editor/:id",
  "/present/:id",
  "/brands",
  "/library",
];

export function StandaloneWebShellPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: StandaloneWebShellPanelProps) {
  const [workspaceName, setWorkspaceName] = useState("Acme Standalone Workspace");
  const [activeRoute, setActiveRoute] = useState<WebRoute>("/decks");
  const [themeVersion, setThemeVersion] = useState("1.0.0");
  const [items, setItems] = useState<WebShellItem[]>([]);
  const [paletteCommands, setPaletteCommands] = useState<Record<string, CommandPaletteEntry[]>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const endpoint = `${baseUrl}/api/v2/rj_gamma/standalone-web-application`;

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

  const loadShells = useCallback(async () => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, { headers: buildHeaders(false) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: WebShellItem[] };
      setItems(data.items ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load web shells");
    } finally {
      setLoading(false);
    }
  }, [authToken, apiKey, endpoint, buildHeaders]);

  useEffect(() => {
    void loadShells();
  }, [loadShells]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const idem = `r30-f38-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: buildHeaders(true, idem),
        body: JSON.stringify({
          workspace_name: workspaceName,
          active_route: activeRoute,
          dtcg_theme_version: themeVersion,
          wcag_aa_verified: true,
        }),
      });
      if (!res.ok) throw new Error(`Create failed: HTTP ${res.status}`);
      await loadShells();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setLoading(false);
    }
  };

  const handleCompleteNextStep = async (item: WebShellItem) => {
    const nextStep = item.onboarding_steps.find((s) => !s.completed);
    if (!nextStep) return;
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}/complete-step`, {
      method: "POST",
      headers: buildHeaders(true),
      body: JSON.stringify({
        step_key: nextStep.step_key,
        expected_version: item.version,
      }),
    });
    if (!res.ok) {
      setError(`Complete step failed: HTTP ${res.status}`);
      return;
    }
    await loadShells();
  };

  const handleCycleRoute = async (item: WebShellItem) => {
    const currentIndex = ROUTE_OPTIONS.indexOf(item.active_route as WebRoute);
    const nextRoute = ROUTE_OPTIONS[(currentIndex + 1) % ROUTE_OPTIONS.length];
    setError(null);
    const res = await fetch(`${endpoint}/${item.id}`, {
      method: "PATCH",
      headers: buildHeaders(true),
      body: JSON.stringify({
        expected_version: item.version,
        active_route: nextRoute,
      }),
    });
    if (!res.ok) {
      setError(`Route update failed: HTTP ${res.status}`);
      return;
    }
    await loadShells();
  };

  const handleLoadPalette = async (shellId: string) => {
    setError(null);
    const res = await fetch(`${endpoint}/${shellId}/command-palette`, {
      headers: buildHeaders(false),
    });
    if (!res.ok) {
      setError(`Command palette failed: HTTP ${res.status}`);
      return;
    }
    const data = (await res.json()) as { commands?: CommandPaletteEntry[] };
    setPaletteCommands((prev) => ({
      ...prev,
      [shellId]: data.commands ?? [],
    }));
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
    await loadShells();
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            R30-F38 — Standalone Web Application
          </h2>
          <p className="text-xs text-slate-500">
            L1 SaaS web shell (contracts.ui.webshell.npm.v1) with W3C DTCG tokens, Cmd/Ctrl+K palette, and guided onboarding.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadShells()}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Refresh
        </button>
      </div>

      <form onSubmit={handleCreate} className="mt-4 flex flex-wrap gap-3">
        <input
          aria-label="Workspace name"
          value={workspaceName}
          onChange={(e) => setWorkspaceName(e.target.value)}
          className="min-w-[220px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <select
          aria-label="Active route"
          value={activeRoute}
          onChange={(e) => setActiveRoute(e.target.value as WebRoute)}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        >
          {ROUTE_OPTIONS.map((route) => (
            <option key={route} value={route}>
              {route}
            </option>
          ))}
        </select>
        <input
          aria-label="DTCG theme version"
          value={themeVersion}
          onChange={(e) => setThemeVersion(e.target.value)}
          className="w-24 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {loading ? "Saving..." : "Create Web Shell"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs font-medium text-red-600">
          {error}
        </p>
      )}

      <ul className="mt-4 divide-y divide-slate-200">
        {items.map((item) => {
          const hasIncompleteStep = item.onboarding_steps.some((s) => !s.completed);
          const cmds = paletteCommands[item.id] ?? [];
          return (
            <li key={item.id} className="py-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-semibold text-slate-900">{item.workspace_name}</span>{" "}
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                    {item.active_route} · DTCG {item.dtcg_theme_version} · {item.status} · v{item.version} · onboarding {item.onboarding_completed_pct}%
                  </span>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={!hasIncompleteStep}
                    onClick={() => void handleCompleteNextStep(item)}
                    className="rounded border border-emerald-300 px-2 py-1 text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
                  >
                    Complete Onboarding Step
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleCycleRoute(item)}
                    className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    Switch Route
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleLoadPalette(item.id)}
                    className="rounded border border-indigo-300 px-2 py-1 text-indigo-700 hover:bg-indigo-50"
                  >
                    Cmd/Ctrl+K Palette
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(item.id)}
                    className="rounded border border-red-300 px-2 py-1 text-red-700 hover:bg-red-50"
                  >
                    Delete
                  </button>
                </div>
              </div>
              {cmds.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {cmds.map((cmd) => (
                    <span
                      key={cmd.command_id}
                      className="rounded bg-indigo-50 px-2 py-0.5 text-[11px] text-indigo-800"
                    >
                      {cmd.title} ({cmd.shortcut})
                    </span>
                  ))}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
