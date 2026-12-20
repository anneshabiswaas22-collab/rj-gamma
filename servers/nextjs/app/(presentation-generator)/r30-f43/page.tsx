"use client";

import React from "react";
import { CitationFactGuardPanel } from "@/components/r30-batch9/CitationFactGuardPanel";

export default function R30F43Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F43
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Evidence-Anchored Citation & Fact-Guard</h1>
      </header>
      <CitationFactGuardPanel />
    </main>
  );
}
