"use client";

import React from "react";
import { FrozenSdkGrantsPanel } from "@/components/r30-batch4/FrozenSdkGrantsPanel";

export default function R30F16Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F16
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Frozen v1.0 OpenAPI/gRPC & Typed Client SDKs</h1>
      </header>
      <FrozenSdkGrantsPanel />
    </main>
  );
}
