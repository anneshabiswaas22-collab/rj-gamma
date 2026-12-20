"use client";

import React from "react";
import { OfflineTauriStudioPanel } from "@/components/r30-batch16/OfflineTauriStudioPanel";

export default function R30F76Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F76
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Offline Tauri Desktop Slide Studio</h1>
      </header>
      <OfflineTauriStudioPanel />
    </main>
  );
}
