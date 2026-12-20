"use client";

import React from "react";
import { FinancialWaterfallMekkoPanel } from "@/components/r30-batch13/FinancialWaterfallMekkoPanel";

export default function R30F63Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F63
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Financial Waterfall, Mekko & Excel-to-Slide</h1>
      </header>
      <FinancialWaterfallMekkoPanel />
    </main>
  );
}
