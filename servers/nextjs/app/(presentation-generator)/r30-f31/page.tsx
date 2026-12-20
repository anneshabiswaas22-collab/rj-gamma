"use client";

import React from "react";
import { SovereignBundlePanel } from "@/components/r30-batch7/SovereignBundlePanel";

export default function R30F31Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F31
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Air-Gapped Sovereign Docker/Helm Bundle</h1>
      </header>
      <SovereignBundlePanel />
    </main>
  );
}
