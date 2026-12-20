"use client";

import React from "react";
import { HybridSearchPanel } from "@/components/r30-batch3/HybridSearchPanel";

export default function R30F14Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F14
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R24 Hybrid Lexical-Vector Search Adapter</h1>
      </header>
      <HybridSearchPanel />
    </main>
  );
}
