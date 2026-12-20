"use client";

import React from "react";
import { LightRagGraphPanel } from "@/components/r30-batch6/LightRagGraphPanel";

export default function R30F28Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F28
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R42 LightRAG Multi-Hop Context Enrichment</h1>
      </header>
      <LightRagGraphPanel />
    </main>
  );
}
