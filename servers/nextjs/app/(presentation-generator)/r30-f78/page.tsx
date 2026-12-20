"use client";

import React from "react";
import { AutonomousQbrRefresherPanel } from "@/components/r30-batch16/AutonomousQbrRefresherPanel";

export default function R30F78Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F78
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Autonomous QBR & Board-Deck Refresher</h1>
      </header>
      <AutonomousQbrRefresherPanel />
    </main>
  );
}
