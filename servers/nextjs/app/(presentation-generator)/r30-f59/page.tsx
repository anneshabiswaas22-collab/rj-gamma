"use client";

import React from "react";
import { RehearsalQaGenPanel } from "@/components/r30-batch12/RehearsalQaGenPanel";

export default function R30F59Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F59
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Speaker-Notes, Pacing & Q&A Rehearsal Gen</h1>
      </header>
      <RehearsalQaGenPanel />
    </main>
  );
}
