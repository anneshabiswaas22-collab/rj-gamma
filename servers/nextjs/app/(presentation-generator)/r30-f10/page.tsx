"use client";

import React from "react";
import { UnifiedAiRouterDlpPanel } from "@/components/r30-batch2/UnifiedAiRouterDlpPanel";

export default function R30F10Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F10
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R38 Unified AI Router & DLP Guardrails</h1>
      </header>
      <UnifiedAiRouterDlpPanel />
    </main>
  );
}
