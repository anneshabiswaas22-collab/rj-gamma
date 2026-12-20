"use client";

import React from "react";
import { I18nRtlCompliancePanel } from "@/components/r30-batch7/I18nRtlCompliancePanel";

export default function R30F33Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F33
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Full i18n, RTL & Regional Compliance Pack</h1>
      </header>
      <I18nRtlCompliancePanel />
    </main>
  );
}
