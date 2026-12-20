"use client";

import React from "react";
import { NarratedVideoPitchPanel } from "@/components/r30-batch2/NarratedVideoPitchPanel";

export default function R30F06Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F06
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R02 Narrated Async Video Pitch Export</h1>
      </header>
      <NarratedVideoPitchPanel />
    </main>
  );
}
