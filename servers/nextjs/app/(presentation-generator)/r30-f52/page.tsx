"use client";

import React from "react";
import { RemotionVoiceoverPanel } from "@/components/r30-batch11/RemotionVoiceoverPanel";

export default function R30F52Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F52
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R09 Remotion Video & R02 Voiceover Bridge</h1>
      </header>
      <RemotionVoiceoverPanel />
    </main>
  );
}
