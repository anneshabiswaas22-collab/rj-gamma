"use client";

import React from "react";
import { LivePresenterPollsPanel } from "@/components/r30-batch14/LivePresenterPollsPanel";

export default function R30F67Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F67
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Live Presenter Mode, Polls & Phone Remote</h1>
      </header>
      <LivePresenterPollsPanel />
    </main>
  );
}
