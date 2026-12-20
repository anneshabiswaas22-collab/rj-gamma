"use client";

import React from "react";
import { GslidesSharepointSyncPanel } from "@/components/r30-batch13/GslidesSharepointSyncPanel";

export default function R30F62Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F62
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Google Slides & M365 SharePoint Live Sync</h1>
      </header>
      <GslidesSharepointSyncPanel />
    </main>
  );
}
