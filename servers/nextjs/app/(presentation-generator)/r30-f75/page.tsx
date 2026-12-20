"use client";

import React from "react";
import { HeadlessQueueCostLedgerPanel } from "@/components/r30-batch15/HeadlessQueueCostLedgerPanel";

export default function R30F75Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F75
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Headless Generation Queue & Cost Ledger</h1>
      </header>
      <HeadlessQueueCostLedgerPanel />
    </main>
  );
}
