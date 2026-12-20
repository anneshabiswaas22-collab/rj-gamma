"use client";

import React from "react";
import { CobrandThemeRestylerPanel } from "@/components/r30-batch15/CobrandThemeRestylerPanel";

export default function R30F74Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F74
        </p>
        <h1 className="text-2xl font-bold text-slate-900">1-Click Co-Brand & Dark/Light Restyler</h1>
      </header>
      <CobrandThemeRestylerPanel />
    </main>
  );
}
