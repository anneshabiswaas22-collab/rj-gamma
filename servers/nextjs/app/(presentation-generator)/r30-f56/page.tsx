"use client";

import React from "react";
import { SlideBranchDiffPanel } from "@/components/r30-batch12/SlideBranchDiffPanel";

export default function R30F56Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F56
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Slide-Level Branching & Visual Diff History</h1>
      </header>
      <SlideBranchDiffPanel />
    </main>
  );
}
