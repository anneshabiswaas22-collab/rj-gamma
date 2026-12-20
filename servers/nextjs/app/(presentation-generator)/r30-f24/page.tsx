"use client";

import React from "react";
import { DeterministicPdfExportPanel } from "@/components/r30-batch5/DeterministicPdfExportPanel";

export default function R30F24Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F24
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R01 Deterministic PDF & Branded Report Export</h1>
      </header>
      <DeterministicPdfExportPanel />
    </main>
  );
}
