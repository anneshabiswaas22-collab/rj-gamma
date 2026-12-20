"use client";

import React from "react";
import { LiveBiChartsPanel } from "@/components/r30-batch9/LiveBiChartsPanel";

export default function R30F42Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F42
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Live R37 SQL BI & R07 Auto-Refresh Charts</h1>
      </header>
      <LiveBiChartsPanel />
    </main>
  );
}
