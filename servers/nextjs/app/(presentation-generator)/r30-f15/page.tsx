"use client";

import React from "react";
import { CiQualitySuitePanel } from "@/components/r30-batch3/CiQualitySuitePanel";

export default function R30F15Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F15
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Automated Contract, Load & Regression CI Suite</h1>
      </header>
      <CiQualitySuitePanel />
    </main>
  );
}
