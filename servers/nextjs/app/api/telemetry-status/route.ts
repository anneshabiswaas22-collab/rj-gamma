import { NextResponse } from "next/server";
import { readUserConfigFile } from "@/lib/user-config-store";

export const dynamic = "force-dynamic";

export async function GET() {
  const userConfigPath = process.env.USER_CONFIG_PATH;
  let fileDisabled: string | undefined;
  if (userConfigPath) {
    try {
      const parsed = readUserConfigFile<{ DISABLE_ANONYMOUS_TRACKING?: string }>(
        userConfigPath
      );
      fileDisabled = parsed?.DISABLE_ANONYMOUS_TRACKING;
    } catch {
      fileDisabled = undefined;
    }
  }
  const flags = [
    process.env.DISABLE_ANONYMOUS_TELEMETRY,
    process.env.DISABLE_ANONYMOUS_TRACKING,
    fileDisabled,
  ].map((value) => String(value ?? "").trim().toLowerCase());
  const telemetryEnabled = flags.includes("false") && !flags.includes("true");
  return NextResponse.json({ telemetryEnabled });
}
