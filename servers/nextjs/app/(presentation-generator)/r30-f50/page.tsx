"use client";

import React from "react";
import { PdfPrintBridgePanel } from "@/components/r30-batch10/PdfPrintBridgePanel";

export default function R30F50Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F50
        </p>
        <h1 className="text-2xl font-bold text-slate-900">R01 Gotenberg PDF/UA-2 & CMYK Print Bridge</h1>
      </header>
      <PdfPrintBridgePanel />
    </main>
  );
}
