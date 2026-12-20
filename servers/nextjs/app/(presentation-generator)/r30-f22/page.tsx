"use client";

import React from "react";
import { CrdtPresencePanel } from "@/components/r30-batch5/CrdtPresencePanel";

export default function R30F22Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F22
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R11 CRDT Multiplayer Co-Editing & Presence</h1>
      </header>
      <CrdtPresencePanel />
    </main>
  );
}
