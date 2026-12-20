"use client";

import React from "react";
import { BrandLockedThemeKitPanel } from "@/components/r30-batch1/BrandLockedThemeKitPanel";

export default function R30F01Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F01
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Brand-Locked Slide Theme & Master Kit</h1>
      </header>
      <BrandLockedThemeKitPanel />
    </main>
  );
}
