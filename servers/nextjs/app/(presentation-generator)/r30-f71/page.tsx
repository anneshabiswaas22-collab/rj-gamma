"use client";

import React from "react";
import { SlideDropoffFeedbackPanel } from "@/components/r30-batch15/SlideDropoffFeedbackPanel";

export default function R30F71Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F71
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Slide-Performance & Drop-Off Feedback Loop</h1>
      </header>
      <SlideDropoffFeedbackPanel />
    </main>
  );
}
