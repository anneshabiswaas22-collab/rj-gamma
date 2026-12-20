"use client";

import React from "react";
import { SsoScimAuditPanel } from "@/components/r30-batch6/SsoScimAuditPanel";

export default function R30F27Page() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          RJ Gamma Roadmap Feature &bull; R30-F27
        </p>
        <h1 className="text-2xl font-bold text-slate-900">SSO (SAML/OIDC), SCIM & Immutable Audit Log</h1>
      </header>
      <SsoScimAuditPanel />
    </main>
  );
}
