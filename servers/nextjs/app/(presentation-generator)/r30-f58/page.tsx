"use client";

import React from "react";
import { CognitiveLoadCriticPanel } from "@/components/r30-batch12/CognitiveLoadCriticPanel";

export default function R30F58Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F58
        </p>
        <h1 className="text-2xl font-bold text-slate-900">AI Cognitive-Load & Visual-Density Critic</h1>
      </header>
      <CognitiveLoadCriticPanel />
    </main>
  );
}
