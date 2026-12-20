"use client";

import React from "react";
import { ExecDashboardsPanel } from "@/components/r30-batch5/ExecDashboardsPanel";

export default function R30F23Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F23
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R37 Embedded Analytics & Executive Dashboards</h1>
      </header>
      <ExecDashboardsPanel />
    </main>
  );
}
