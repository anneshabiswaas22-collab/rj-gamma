"use client";

import React from "react";
import { CustomDiagramGenPanel } from "@/components/r30-batch1/CustomDiagramGenPanel";

export default function R30F04Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F04
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R17 Custom Illustration & Diagram Gen</h1>
      </header>
      <CustomDiagramGenPanel />
    </main>
  );
}
