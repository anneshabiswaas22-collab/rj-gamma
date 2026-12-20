"use client";

import React from "react";
import { TelemetryMeteringPanel } from "@/components/r30-batch3/TelemetryMeteringPanel";

export default function R30F11Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F11
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R07 Telemetry, Error & Usage Metering Hook</h1>
      </header>
      <TelemetryMeteringPanel />
    </main>
  );
}
