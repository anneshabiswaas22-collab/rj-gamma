"use client";

import React from "react";
import { WorkflowBridgePanel } from "@/components/r30-batch3/WorkflowBridgePanel";

export default function R30F13Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F13
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R03 CloudEvents & Durable Workflow Bridge</h1>
      </header>
      <WorkflowBridgePanel />
    </main>
  );
}
