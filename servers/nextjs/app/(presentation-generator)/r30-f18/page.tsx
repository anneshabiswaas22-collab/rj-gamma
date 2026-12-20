"use client";

import React from "react";
import { ZeroKnowledgeVaultPanel } from "@/components/r30-batch4/ZeroKnowledgeVaultPanel";

export default function R30F18Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F18
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R08 Zero-Knowledge E2EE Sensitive Vault Mode</h1>
      </header>
      <ZeroKnowledgeVaultPanel />
    </main>
  );
}
