"use client";

import React from "react";
import { GeoReplicationPanel } from "@/components/r30-batch8/GeoReplicationPanel";

export default function R30F36Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F36
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Active-Active Multi-Region Geo-Replication</h1>
      </header>
      <GeoReplicationPanel />
    </main>
  );
}
