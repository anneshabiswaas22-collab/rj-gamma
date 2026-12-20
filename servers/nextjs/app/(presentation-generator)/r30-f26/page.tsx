"use client";

import React from "react";
import { BrandedEmailEdgePanel } from "@/components/r30-batch6/BrandedEmailEdgePanel";

export default function R30F26Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F26
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R25 Branded Email Edge & Inbound Reply Pipe</h1>
      </header>
      <BrandedEmailEdgePanel />
    </main>
  );
}
