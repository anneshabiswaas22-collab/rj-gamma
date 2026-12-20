"use client";

import React from "react";
import { NeuralOcrIngestPanel } from "@/components/r30-batch6/NeuralOcrIngestPanel";

export default function R30F30Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F30
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R34 Neural OCR & R43 Attachment Ingestion</h1>
      </header>
      <NeuralOcrIngestPanel />
    </main>
  );
}
