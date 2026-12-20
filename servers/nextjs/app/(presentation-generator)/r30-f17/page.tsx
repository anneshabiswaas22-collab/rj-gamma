"use client";

import React from "react";
import { StoragePartitionBackupPanel } from "@/components/r30-batch4/StoragePartitionBackupPanel";

export default function R30F17Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F17
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Postgres/Object-Store Partitioning & Backup</h1>
      </header>
      <StoragePartitionBackupPanel />
    </main>
  );
}
