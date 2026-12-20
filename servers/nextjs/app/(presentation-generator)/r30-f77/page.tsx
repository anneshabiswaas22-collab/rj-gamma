"use client";

import React from "react";
import { McpSlidePatchServerPanel } from "@/components/r30-batch16/McpSlidePatchServerPanel";

export default function R30F77Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F77
        </p>
        <h1 className="text-2xl font-bold text-slate-900">MCP Deck-Authoring & Slide-Patch Server</h1>
      </header>
      <McpSlidePatchServerPanel />
    </main>
  );
}
