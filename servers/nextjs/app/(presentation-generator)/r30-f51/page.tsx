"use client";

import React from "react";
import { VdrNdaPublishPanel } from "@/components/r30-batch11/VdrNdaPublishPanel";

export default function R30F51Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F51
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R35 Papermark 1-Click VDR & NDA Publish</h1>
      </header>
      <VdrNdaPublishPanel />
    </main>
  );
}
