"use client";

import React from "react";
import { VoiceTtsCommandPanel } from "@/components/r30-batch6/VoiceTtsCommandPanel";

export default function R30F29Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F29
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R02 Multilingual TTS & R10 Voice Command Mode</h1>
      </header>
      <VoiceTtsCommandPanel />
    </main>
  );
}
