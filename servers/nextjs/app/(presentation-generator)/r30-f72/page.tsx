"use client";

import React from "react";
import { ClientSanitizedClonerPanel } from "@/components/r30-batch15/ClientSanitizedClonerPanel";

export default function R30F72Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F72
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Client-Sanitized Case-Study Deck Cloner</h1>
      </header>
      <ClientSanitizedClonerPanel />
    </main>
  );
}
