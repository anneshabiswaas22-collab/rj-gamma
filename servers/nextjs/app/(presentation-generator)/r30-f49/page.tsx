"use client";

import React from "react";
import { AbmBatchApiPanel } from "@/components/r30-batch10/AbmBatchApiPanel";

export default function R30F49Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F49
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Programmatic 1,000-Deck/Min ABM Batch API</h1>
      </header>
      <AbmBatchApiPanel />
    </main>
  );
}
