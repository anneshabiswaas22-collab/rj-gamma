"use client";

import React from "react";
import { FeatureFlagsRolloutPanel } from "@/components/r30-batch5/FeatureFlagsRolloutPanel";

export default function R30F25Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F25
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R16 Feature Flags & Controlled Rollout SDK</h1>
      </header>
      <FeatureFlagsRolloutPanel />
    </main>
  );
}
