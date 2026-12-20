"use client";

import React from "react";
import { DocTranscriptIngestPanel } from "@/components/r30-batch14/DocTranscriptIngestPanel";

export default function R30F69Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F69
        </p>
        <h1 className="text-2xl font-bold text-slate-900">PDF/DOCX/Meeting-Transcript-to-Deck Ingest</h1>
      </header>
      <DocTranscriptIngestPanel />
    </main>
  );
}
