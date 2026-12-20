"use client";

import React from "react";
import { MultiplayerCoEditingPanel } from "@/components/r30-batch1/MultiplayerCoEditingPanel";

export default function R30F05Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F05
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R11 Multiplayer Live Deck Co-Editing</h1>
      </header>
      <MultiplayerCoEditingPanel />
    </main>
  );
}
