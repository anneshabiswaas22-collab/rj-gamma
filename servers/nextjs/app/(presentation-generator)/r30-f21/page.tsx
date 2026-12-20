"use client";

import React from "react";
import { EdgeCacheLatencyPanel } from "@/components/r30-batch5/EdgeCacheLatencyPanel";

export default function R30F21Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F21
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Edge Caching, Streaming & Latency Optimization</h1>
      </header>
      <EdgeCacheLatencyPanel />
    </main>
  );
}
