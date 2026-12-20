"use client";

import React from "react";
import { ArchDiagramBlocksPanel } from "@/components/r30-batch12/ArchDiagramBlocksPanel";

export default function R30F60Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F60
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Native Mermaid, PlantUML & Arch-Diagram Blocks</h1>
      </header>
      <ArchDiagramBlocksPanel />
    </main>
  );
}
