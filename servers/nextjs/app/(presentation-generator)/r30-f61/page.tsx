"use client";

import React from "react";
import { SovereignDeckStackPanel } from "@/components/r30-batch13/SovereignDeckStackPanel";

export default function R30F61Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F61
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Sovereign Air-Gapped Self-Hosted Deck Stack</h1>
      </header>
      <SovereignDeckStackPanel />
    </main>
  );
}
