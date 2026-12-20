"use client";

import React from "react";
import { OpenWeightModelRoutingPanel } from "@/components/r30-batch16/OpenWeightModelRoutingPanel";

export default function R30F79Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F79
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Open-Weight AI Model Research & Commercial-Safe Routing</h1>
      </header>
      <OpenWeightModelRoutingPanel />
    </main>
  );
}
