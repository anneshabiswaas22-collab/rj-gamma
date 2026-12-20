"use client";

import React from "react";
import { CrmDealToDeckPanel } from "@/components/r30-batch11/CrmDealToDeckPanel";

export default function R30F53Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F53
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Bidirectional R26 CRM Deal-to-Deck Engine</h1>
      </header>
      <CrmDealToDeckPanel />
    </main>
  );
}
