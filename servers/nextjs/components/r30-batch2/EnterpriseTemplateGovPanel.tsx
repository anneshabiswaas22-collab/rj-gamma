'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  HardDrive,
  Layers,
  Lock,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Workflow,
} from 'lucide-react';

export interface TemplatePolicyRecord {
  id: string;
  template_id: string;
  tenant_id: string;
  capability_scope: string;
  max_cpu_ms: number;
  max_memory_mb: number;
  policy_hash: string;
  created_at: string;
}

export interface LifecycleHookRecord {
  hook_id: string;
  phase: 'init' | 'validate' | 'render' | 'seal';
  depends_on: string[];
  required_capabilities: string[];
  estimated_cpu_ms: number;
  estimated_memory_mb: number;
}

export interface ExecutionPlanStep {
  order: number;
  hook_id: string;
  source_phase: string;
  canonical_phase: string;
  required_capabilities: string[];
  estimated_cpu_ms: number;
  estimated_memory_mb: number;
  cumulative_cpu_ms: number;
}

export interface TemplateGovernanceSchedule {
  algorithm: string;
  execution_order: string[];
  node_count: number;
  edge_count: number;
  execution_plan: ExecutionPlanStep[];
  abi_lens: {
    lens_id: string;
    source_abi: string;
    target_abi: string;
    compat_flags: string[];
  };
}

export interface TemplateGovernanceHistoryEntry {
  version: number;
  status: string;
  abi_version: string;
  previous_checksum: string;
  audit_checksum: string;
  timestamp: string;
  reason: string;
}

export interface TemplateGovernanceRecord {
  schema_version: string;
  feature_id: string;
  event_type: string;
  template_id: string;
  tenant_id: string;
  idempotency_key: string;
  request_hash: string;
  status: 'DRAFT' | 'SCHEDULED' | 'ACTIVE' | 'SUSPENDED' | 'RETIRED' | 'DEGRADED_FALLBACK';
  version: number;
  abi_version: string;
  audit_checksum: string;
  template_name: string;
  template_key: string;
  metadata: Record<string, unknown>;
  lifecycle_hooks: LifecycleHookRecord[];
  schedule: TemplateGovernanceSchedule;
  quota_summary: {
    declared_capabilities: string[];
    total_hook_cpu_ms: number;
    peak_hook_memory_mb: number;
    max_declared_cpu_ms: number;
    max_declared_memory_mb: number;
    hard_limit_cpu_ms: number;
    hard_limit_memory_mb: number;
  };
  degraded_fallback_used: boolean;
  isolate_mode: string;
  previous_checksum: string;
  history: TemplateGovernanceHistoryEntry[];
  policies: TemplatePolicyRecord[];
  server_latency_ms: number;
  created_at: string;
  updated_at: string;
}

export interface EnterpriseTemplateGovPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
  initialRecords?: TemplateGovernanceRecord[];
  onRecordChange?: (record: TemplateGovernanceRecord) => void;
}

const DEFAULT_API_BASE = '/api/v2/rj_gamma/enterprise-template-governance-r22';

const SUPPORTED_CAPABILITIES = [
  'template.read',
  'template.render',
  'assets.read',
  'theme.apply',
  'layout.measure',
  'telemetry.emit',
] as const;

const ABI_OPTIONS = ['1.0', '1.1', '2.0'] as const;

const STATUS_BADGE_STYLES: Record<string, string> = {
  DRAFT: 'bg-slate-100 text-slate-700 border-slate-300',
  SCHEDULED: 'bg-sky-100 text-sky-800 border-sky-300',
  ACTIVE: 'bg-emerald-100 text-emerald-800 border-emerald-300',
  SUSPENDED: 'bg-amber-100 text-amber-800 border-amber-300',
  RETIRED: 'bg-zinc-200 text-zinc-700 border-zinc-400',
  DEGRADED_FALLBACK: 'bg-rose-100 text-rose-800 border-rose-300',
};

interface StreamEventRow {
  id: string;
  event: string;
  data: string;
}

function parseSsePayload(rawText: string): StreamEventRow[] {
  const blocks = rawText.split(/\n\n+/).filter((b) => b.trim().length > 0);
  const parsed: StreamEventRow[] = [];
  for (const block of blocks) {
    let id = '';
    let event = '';
    const dataLines: string[] = [];
    for (const line of block.split('\n')) {
      if (line.startsWith('id:')) {
        id = line.slice(3).trim();
      } else if (line.startsWith('event:')) {
        event = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length > 0) {
      parsed.push({ id, event, data: dataLines.join('\n') });
    }
  }
  return parsed;
}

export const EnterpriseTemplateGovPanel: React.FC<EnterpriseTemplateGovPanelProps> = ({
  apiBaseUrl = DEFAULT_API_BASE,
  authToken,
  apiKey,
  initialRecords = [],
  onRecordChange,
}) => {
  const [records, setRecords] = useState<TemplateGovernanceRecord[]>(initialRecords);
  const [selectedId, setSelectedId] = useState<string | null>(
    initialRecords.length > 0 ? initialRecords[0].template_id : null
  );
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [streamEvents, setStreamEvents] = useState<StreamEventRow[]>([]);

  // Create form state
  const [templateName, setTemplateName] = useState<string>('Executive Quarterly Board Deck');
  const [templateKey, setTemplateKey] = useState<string>('tpl-exec-q4');
  const [abiVersion, setAbiVersion] = useState<string>('2.0');
  const [selectedCapabilities, setSelectedCapabilities] = useState<string[]>([
    'template.read',
    'template.render',
    'theme.apply',
  ]);
  const [maxCpuMs, setMaxCpuMs] = useState<number>(1500);
  const [maxMemoryMb, setMaxMemoryMb] = useState<number>(256);

  const authHeaders = useMemo<Record<string, string>>(() => {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (authToken) {
      headers.Authorization = `Bearer ${authToken}`;
    if (apiKey) { headers["X-API-Key"] = apiKey; }
    }
    return headers;
  }, [authToken, apiKey]);

  const selectedRecord = useMemo(
    () => records.find((r) => r.template_id === selectedId) ?? null,
    [records, selectedId]
  );

  const fetchRecords = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: 'GET',
        headers: authHeaders,
        credentials: 'include',
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.message || `Failed to load records (${res.status})`);
      }
      const items: TemplateGovernanceRecord[] = Array.isArray(body?.items) ? body.items : [];
      setRecords(items);
      if (items.length > 0 && !items.some((i) => i.template_id === selectedId)) {
        setSelectedId(items[0].template_id);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to fetch governance records.');
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, authHeaders, selectedId]);

  useEffect(() => {
    if (initialRecords.length === 0) {
      void fetchRecords();
    }
  }, [fetchRecords, initialRecords.length]);

  const toggleCapability = (scope: string) => {
    setSelectedCapabilities((prev) =>
      prev.includes(scope) ? prev.filter((item) => item !== scope) : [...prev, scope]
    );
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedCapabilities.length === 0) {
      setErrorMsg('Select at least one sandbox capability scope.');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    setStatusBanner(null);
    try {
      const primaryCap = selectedCapabilities[0];
      const renderCap = selectedCapabilities.includes('template.render')
        ? 'template.render'
        : primaryCap;

      const payload = {
        template_name: templateName.trim(),
        template_key: templateKey.trim(),
        abi_version: abiVersion,
        target_status: 'ACTIVE',
        policies: selectedCapabilities.map((scope) => ({
          capability_scope: scope,
          max_cpu_ms: maxCpuMs,
          max_memory_mb: maxMemoryMb,
        })),
        lifecycle_hooks: [
          {
            hook_id: 'hook-init',
            phase: 'init',
            depends_on: [],
            required_capabilities: [primaryCap],
            estimated_cpu_ms: Math.min(100, maxCpuMs),
            estimated_memory_mb: Math.min(64, maxMemoryMb),
          },
          {
            hook_id: 'hook-validate',
            phase: 'validate',
            depends_on: ['hook-init'],
            required_capabilities: [primaryCap],
            estimated_cpu_ms: Math.min(120, maxCpuMs),
            estimated_memory_mb: Math.min(64, maxMemoryMb),
          },
          {
            hook_id: 'hook-render',
            phase: 'render',
            depends_on: ['hook-validate'],
            required_capabilities: [renderCap],
            estimated_cpu_ms: Math.min(250, maxCpuMs),
            estimated_memory_mb: Math.min(128, maxMemoryMb),
          },
          {
            hook_id: 'hook-seal',
            phase: 'seal',
            depends_on: ['hook-render'],
            required_capabilities: [primaryCap],
            estimated_cpu_ms: Math.min(80, maxCpuMs),
            estimated_memory_mb: Math.min(64, maxMemoryMb),
          },
        ],
        metadata: { source: 'enterprise-template-gov-panel' },
      };

      const idemKey = `r30-f08-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await fetch(apiBaseUrl, {
        method: 'POST',
        headers: {
          ...authHeaders,
          'Idempotency-Key': idemKey,
        },
        credentials: 'include',
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.message || `Failed to schedule template (${res.status})`);
      }

      const createdRecord = body as TemplateGovernanceRecord;
      setRecords((prev) => [
        createdRecord,
        ...prev.filter((r) => r.template_id !== createdRecord.template_id),
      ]);
      setSelectedId(createdRecord.template_id);
      setStatusBanner(
        `Scheduled ${createdRecord.template_name} (v${createdRecord.version}, ABI ${createdRecord.abi_version}).`
      );
      onRecordChange?.(createdRecord);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to create governance record.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleTransitionStatus = async (
    record: TemplateGovernanceRecord,
    nextStatus: TemplateGovernanceRecord['status']
  ) => {
    setSubmitting(true);
    setErrorMsg(null);
    setStatusBanner(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${encodeURIComponent(record.template_id)}`, {
        method: 'PATCH',
        headers: authHeaders,
        credentials: 'include',
        body: JSON.stringify({
          expected_version: record.version,
          target_status: nextStatus,
          reason: `Panel transition to ${nextStatus}`,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.message || `Status update failed (${res.status})`);
      }
      const updated = body as TemplateGovernanceRecord;
      setRecords((prev) =>
        prev.map((item) => (item.template_id === updated.template_id ? updated : item))
      );
      setStatusBanner(
        `Updated ${updated.template_name} to ${updated.status} (v${updated.version}).`
      );
      onRecordChange?.(updated);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to transition governance state.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleLoadStream = async (templateId: string) => {
    setErrorMsg(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${encodeURIComponent(templateId)}/stream`, {
        method: 'GET',
        headers: authHeaders,
        credentials: 'include',
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(errBody?.message || `SSE stream failed (${res.status})`);
      }
      const rawText = await res.text();
      setStreamEvents(parseSsePayload(rawText));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to read CloudEvents stream.');
    }
  };

  const handleDelete = async (templateId: string) => {
    setSubmitting(true);
    setErrorMsg(null);
    setStatusBanner(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${encodeURIComponent(templateId)}`, {
        method: 'DELETE',
        headers: authHeaders,
        credentials: 'include',
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.message || `Cascading delete failed (${res.status})`);
      }
      setRecords((prev) => {
        const remaining = prev.filter((item) => item.template_id !== templateId);
        setSelectedId(remaining.length > 0 ? remaining[0].template_id : null);
        return remaining;
      });
      setStreamEvents([]);
      setStatusBanner(`Deleted template ${templateId} and ${body?.deleted_policies ?? 0} policies.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to delete governance record.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section
      className="w-full rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      aria-label="Enterprise Template Governance R22 Panel"
    >
      <header className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-lg font-semibold text-slate-900">
              Enterprise Template Governance R22
            </h2>
            <p className="text-xs text-slate-500">
              Capability-based sandboxed isolate scheduler · Kahn DAG · Versioned ABI Lenses
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void fetchRecords()}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </header>

      {errorMsg && (
        <div
          role="alert"
          className="mb-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-800"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {statusBanner && (
        <div
          role="status"
          className="mb-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{statusBanner}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Create Governed Template Form */}
        <form
          onSubmit={(e) => void handleCreate(e)}
          className="space-y-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4 lg:col-span-5"
        >
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800">
            <Plus className="h-4 w-4 text-indigo-600" />
            Schedule Governed Template
          </h3>

          <div className="space-y-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Template Name</label>
              <input
                type="text"
                required
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">Template Key</label>
                <input
                  type="text"
                  required
                  value={templateKey}
                  onChange={(e) => setTemplateKey(e.target.value)}
                  className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">ABI Version</label>
                <select
                  value={abiVersion}
                  onChange={(e) => setAbiVersion(e.target.value)}
                  className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
                >
                  {ABI_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      ABI v{opt}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 flex items-center gap-1 text-xs font-medium text-slate-700">
                  <Cpu className="h-3.5 w-3.5 text-slate-500" />
                  Max CPU (ms)
                </label>
                <input
                  type="number"
                  min={1}
                  max={5000}
                  value={maxCpuMs}
                  onChange={(e) => setMaxCpuMs(Number(e.target.value))}
                  className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label className="mb-1 flex items-center gap-1 text-xs font-medium text-slate-700">
                  <HardDrive className="h-3.5 w-3.5 text-slate-500" />
                  Max RAM (MB)
                </label>
                <input
                  type="number"
                  min={16}
                  max={1024}
                  value={maxMemoryMb}
                  onChange={(e) => setMaxMemoryMb(Number(e.target.value))}
                  className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
            </div>

            <div>
              <span className="mb-1.5 block text-xs font-medium text-slate-700">
                Capability Scopes
              </span>
              <div className="grid grid-cols-2 gap-2">
                {SUPPORTED_CAPABILITIES.map((scope) => {
                  const checked = selectedCapabilities.includes(scope);
                  return (
                    <label
                      key={scope}
                      className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs ${
                        checked
                          ? 'border-indigo-300 bg-indigo-50 text-indigo-900'
                          : 'border-slate-200 bg-white text-slate-600'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleCapability(scope)}
                        className="rounded border-slate-300 text-indigo-600"
                      />
                      <span className="truncate font-mono">{scope}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {submitting ? 'Scheduling Isolate...' : 'Validate & Schedule Template'}
          </button>
        </form>

        {/* Right: Governed Templates List & Detail Inspector */}
        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="mb-3 flex items-center justify-between text-sm font-semibold text-slate-800">
              <span className="flex items-center gap-2">
                <Layers className="h-4 w-4 text-indigo-600" />
                Governed Templates ({records.length})
              </span>
            </h3>

            {records.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-500">
                No governed templates found for this tenant.
              </p>
            ) : (
              <div className="space-y-2">
                {records.map((rec) => {
                  const isSelected = rec.template_id === selectedId;
                  const badgeStyle =
                    STATUS_BADGE_STYLES[rec.status] ?? 'bg-slate-100 text-slate-700 border-slate-300';
                  return (
                    <button
                      key={rec.template_id}
                      type="button"
                      onClick={() => {
                        setSelectedId(rec.template_id);
                        setStreamEvents([]);
                      }}
                      className={`flex w-full items-center justify-between rounded-lg border px-3 py-2.5 text-left transition ${
                        isSelected
                          ? 'border-indigo-400 bg-indigo-50/50'
                          : 'border-slate-200 bg-white hover:bg-slate-50'
                      }`}
                    >
                      <div>
                        <div className="text-sm font-medium text-slate-900">{rec.template_name}</div>
                        <div className="font-mono text-xs text-slate-500">
                          {rec.template_key} · v{rec.version} · ABI {rec.abi_version}
                        </div>
                      </div>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${badgeStyle}`}
                      >
                        {rec.status}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {selectedRecord && (
            <div className="space-y-4 rounded-lg border border-slate-200 bg-slate-50/50 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="text-sm font-semibold text-slate-900">
                    {selectedRecord.template_name}
                  </h4>
                  <p className="font-mono text-[11px] text-slate-500">
                    ID: {selectedRecord.template_id} · Lens: {selectedRecord.schedule.abi_lens.lens_id}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() =>
                      void handleTransitionStatus(
                        selectedRecord,
                        selectedRecord.status === 'ACTIVE' ? 'SUSPENDED' : 'ACTIVE'
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                  >
                    <Lock className="h-3.5 w-3.5" />
                    {selectedRecord.status === 'ACTIVE' ? 'Suspend' : 'Activate'}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleLoadStream(selectedRecord.template_id)}
                    className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
                  >
                    <Activity className="h-3.5 w-3.5" />
                    CloudEvents SSE
                  </button>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => void handleDelete(selectedRecord.template_id)}
                    className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Delete
                  </button>
                </div>
              </div>

              {/* Kahn Topological Execution Order */}
              <div className="rounded-md border border-slate-200 bg-white p-3">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <Workflow className="h-3.5 w-3.5 text-indigo-600" />
                  Kahn Topological Hook Order ({selectedRecord.schedule.node_count} hooks,{' '}
                  {selectedRecord.schedule.edge_count} edges)
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {selectedRecord.schedule.execution_plan.map((step) => (
                    <span
                      key={step.hook_id}
                      className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-800"
                    >
                      {step.order}. {step.hook_id} ({step.canonical_phase})
                    </span>
                  ))}
                </div>
              </div>

              {/* Capability Policies */}
              <div className="overflow-x-auto rounded-md border border-slate-200 bg-white">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                    <tr>
                      <th className="px-3 py-2 font-medium">Capability Scope</th>
                      <th className="px-3 py-2 font-medium">CPU Limit</th>
                      <th className="px-3 py-2 font-medium">RAM Limit</th>
                      <th className="px-3 py-2 font-medium">Policy Hash</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {selectedRecord.policies.map((pol) => (
                      <tr key={pol.id}>
                        <td className="px-3 py-1.5 font-mono text-slate-900">
                          {pol.capability_scope}
                        </td>
                        <td className="px-3 py-1.5 text-slate-700">{pol.max_cpu_ms} ms</td>
                        <td className="px-3 py-1.5 text-slate-700">{pol.max_memory_mb} MB</td>
                        <td className="px-3 py-1.5 font-mono text-[11px] text-slate-500">
                          {pol.policy_hash.slice(0, 16)}...
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="rounded-md border border-slate-200 bg-white px-3 py-2 font-mono text-[11px] text-slate-600">
                HMAC-SHA256 Seal: {selectedRecord.audit_checksum}
              </div>

              {streamEvents.length > 0 && (
                <div className="rounded-md border border-indigo-200 bg-indigo-50/40 p-3">
                  <div className="mb-1.5 text-xs font-semibold text-indigo-900">
                    CloudEvents 1.0 SSE Stream ({streamEvents.length})
                  </div>
                  <div className="space-y-1.5">
                    {streamEvents.map((evt, idx) => (
                      <pre
                        key={`${evt.id}-${idx}`}
                        className="overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-emerald-300"
                      >
                        {`id: ${evt.id}\nevent: ${evt.event}\ndata: ${evt.data}`}
                      </pre>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
};

export default EnterpriseTemplateGovPanel;
