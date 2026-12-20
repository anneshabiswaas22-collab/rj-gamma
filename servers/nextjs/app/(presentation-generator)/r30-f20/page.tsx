"use client";

import React from "react";
import { BillingMeteringPanel } from "@/components/r30-batch4/BillingMeteringPanel";

export default function R30F20Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F20
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Stripe/Usage Metering & Self-Serve Billing</h1>
      </header>
      <BillingMeteringPanel />
    </main>
  );
}
