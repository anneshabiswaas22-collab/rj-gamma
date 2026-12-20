"use client";

import React from "react";
import { WcagAccessibilityAuditorPanel } from "@/components/r30-batch14/WcagAccessibilityAuditorPanel";

export default function R30F66Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F66
        </p>
        <h1 className="text-2xl font-bold text-slate-900">WCAG 2.2 AA Slide Accessibility Auditor</h1>
      </header>
      <WcagAccessibilityAuditorPanel />
    </main>
  );
}
