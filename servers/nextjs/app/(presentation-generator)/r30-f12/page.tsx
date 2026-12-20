"use client";

import React from "react";
import { TypedMcpServerPanel } from "@/components/r30-batch3/TypedMcpServerPanel";

export default function R30F12Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F12
        </p>
        <h1 className="text-2xl font-bold text-slate-900">Typed MCP Server & Tool-Schema Contract</h1>
      </header>
      <TypedMcpServerPanel />
    </main>
  );
}
