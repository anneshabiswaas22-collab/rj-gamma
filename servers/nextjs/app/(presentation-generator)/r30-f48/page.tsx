"use client";

import React from "react";
import { PptxChartCompilerPanel } from "@/components/r30-batch10/PptxChartCompilerPanel";

export default function R30F48Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F48
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Native Editable PPTX `<c:chart>` XML Compiler</h1>
      </header>
      <PptxChartCompilerPanel />
    </main>
  );
}
