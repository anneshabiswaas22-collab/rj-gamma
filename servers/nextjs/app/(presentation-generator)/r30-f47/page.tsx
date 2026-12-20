"use client";

import React from "react";
import { BrandLinterPanel } from "@/components/r30-batch10/BrandLinterPanel";

export default function R30F47Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F47
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Brand-Guardrail Linter & 1-Click Auto-Fix</h1>
      </header>
      <BrandLinterPanel />
    </main>
  );
}
