"use client";

import React, { useCallback, useState } from "react";

export interface StoragePartitionBackupPanelProps {
  apiBaseUrl?: string;
  authToken?: string;
  apiKey?: string;
}

interface PartitionSlice {
  partition_key: string;
  shard_index: number;
  month: string;
  object_prefix: string;
}

interface BackupManifest {
  backup_id: string;
  partition_key: string;
  snapshot_uri: string;
  checksum_sha256: string;
  size_bytes: number;
  retention_days: number;
  created_at: string;
}

interface PartitionCatalogResult {
  catalog_id: string;
  table_name: string;
  status: string;
  version: number;
  shard_count: number;
  shard_index: number;
  range_start: string;
  range_end: string;
  month_count: number;
  planner_p95_ms: number;
  sla_within_90ms: boolean;
  partitions: PartitionSlice[];
  backups?: BackupManifest[];
}

export function StoragePartitionBackupPanel({
  apiBaseUrl = "/api/v2/rj_gamma/postgres-object-store-partitioning-backup",
  authToken,
  apiKey,
}: StoragePartitionBackupPanelProps) {
  const [tableName, setTableName] = useState("rj_gamma_presentations");
  const [shardCount, setShardCount] = useState("16");
  const [rangeStart, setRangeStart] = useState("2026-01");
  const [rangeEnd, setRangeEnd] = useState("2026-06");
  const [catalog, setCatalog] = useState<PartitionCatalogResult | null>(null);
  const [lastBackup, setLastBackup] = useState<BackupManifest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean) => {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f17-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [apiKey, authToken]
  );

  const handleCreateCatalog = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setLastBackup(null);
    try {
      const res = await fetch(apiBaseUrl, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          table_name: tableName,
          shard_count: Number(shardCount) || 16,
          range_start: rangeStart,
          range_end: rangeEnd,
        }),
      });
      const body = await res.json();
      if (!res.ok) setError(body.message || `Partition plan failed (${res.status})`);
      else setCatalog(body as PartitionCatalogResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleTriggerBackup = async () => {
    if (!catalog) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${catalog.catalog_id}/backup`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          size_bytes: 2097152,
          retention_days: 30,
          payload_digest_input: `${catalog.catalog_id}-v${catalog.version}`,
        }),
      });
      const body = await res.json();
      if (res.ok) setLastBackup(body as BackupManifest);
      else setError(body.message || `Backup manifest failed (${res.status})`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleFreeze = async () => {
    if (!catalog) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${catalog.catalog_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({ expected_version: catalog.version, status: "FROZEN" }),
      });
      const body = await res.json();
      if (res.ok) setCatalog(body as PartitionCatalogResult);
      else setError(body.message || `Update failed (${res.status})`);
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!catalog) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/${catalog.catalog_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false),
      });
      if (res.ok) {
        setCatalog(null);
        setLastBackup(null);
      } else {
        setError(`Delete failed (${res.status})`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="r30-f17-heading" className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 id="r30-f17-heading" className="text-lg font-semibold text-slate-900">
        R30-F17: Postgres/Object-Store Partitioning &amp; Backup
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic tenant-hash sharding, monthly time-range planning, SHA-256 backup manifests, and &lt;90ms P95 SLA.
      </p>
      <form onSubmit={handleCreateCatalog} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="f17-table-name" className="block text-xs font-medium text-slate-700">Table Name</label>
            <input id="f17-table-name" value={tableName} onChange={(e) => setTableName(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f17-shards" className="block text-xs font-medium text-slate-700">Shard Count</label>
            <input id="f17-shards" type="number" min={1} max={256} value={shardCount} onChange={(e) => setShardCount(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f17-start" className="block text-xs font-medium text-slate-700">Range Start (YYYY-MM)</label>
            <input id="f17-start" value={rangeStart} onChange={(e) => setRangeStart(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
          <div>
            <label htmlFor="f17-end" className="block text-xs font-medium text-slate-700">Range End (YYYY-MM)</label>
            <input id="f17-end" value={rangeEnd} onChange={(e) => setRangeEnd(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" required />
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="submit" disabled={loading} className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {loading ? "Planning..." : "Plan Partitions"}
          </button>
          {catalog && (
            <>
              <button type="button" onClick={handleTriggerBackup} disabled={loading} className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700">
                Create Backup Manifest
              </button>
              <button type="button" onClick={handleFreeze} disabled={loading} className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700">
                Freeze (v{catalog.version})
              </button>
              <button type="button" onClick={handleDelete} disabled={loading} className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700">
                Archive Catalog
              </button>
            </>
          )}
        </div>
      </form>
      {error && <div role="alert" className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
      {catalog && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {catalog.table_name} — <span className="font-mono">{catalog.status}</span>
          </div>
          <div className="mt-1 text-xs text-slate-600">
            Shard: {catalog.shard_index}/{catalog.shard_count} | Range: {catalog.range_start}..{catalog.range_end} ({catalog.month_count} months) | P95: {catalog.planner_p95_ms}ms ({catalog.sla_within_90ms ? "SLA OK" : "SLA BREACH"})
          </div>
        </div>
      )}
      {lastBackup && (
        <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
          <div className="font-medium">Backup Manifest: {lastBackup.backup_id}</div>
          <div className="mt-1 font-mono break-all">SHA-256: {lastBackup.checksum_sha256}</div>
          <div className="mt-1 break-all">URI: {lastBackup.snapshot_uri}</div>
        </div>
      )}
    </section>
  );
}

export default StoragePartitionBackupPanel;
