"use client";

import React from "react";
import { MultiFormatReflowPanel } from "@/components/r30-batch13/MultiFormatReflowPanel";

export default function R30F65Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F65
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Multi-Format Reflow (16:9 <-> Memo <-> Mobile)</h1>
      </header>
      <MultiFormatReflowPanel />
    </main>
  );
}
