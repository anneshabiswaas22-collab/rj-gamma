"use client";

import React from "react";
import { MetricCalloutCard } from "@/components/r30-batch15/CustomSlideComponentSdkPanel";

export default function R30F73Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F73
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Custom React/Tailwind Slide-Component SDK</h1>
      </header>
      <MetricCalloutCard />
    </main>
  );
}
