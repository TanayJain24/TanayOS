"use client";

// Settings → Install as an app: TanayOS as its own Chrome window with a Dock icon (web app manifest in app/manifest.ts).

import { Download } from "lucide-react";
import { Section } from "@/components/common/page";
import { promptInstall, useInstallState } from "@/lib/install";

export function InstallSection() {
  const state = useInstallState();
  return (
    <Section
      title="Install as an app"
      right={
        state === "installed" ? (
          <span className="inline-flex items-center rounded-full border border-[#4ade80]/35 bg-[#4ade80]/[0.08] px-2 py-0.5 font-mono text-[10.5px] text-[#4ade80]">
            Running as an app ✓
          </span>
        ) : (
          <button
            type="button"
            disabled={state !== "available"}
            onClick={() => void promptInstall()}
            title={state === "available" ? "Install TanayOS as its own app" : "Chrome hasn't offered installation on this page — use the menu steps below"}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.05] px-2.5 py-1 text-[12px] text-white/85 transition-colors enabled:hover:border-white/20 enabled:hover:bg-white/[0.09] disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Download className="size-3.5" /> Install TanayOS
          </button>
        )
      }
    >
      <div className="space-y-2 text-sm leading-relaxed text-white/60">
        <p>
          Run TanayOS in its own window with a Dock icon, separate from your browser tabs. In Chrome, click the install icon at the right of the
          address bar, or open the <span className="text-white/85">⋮</span> menu → <span className="text-white/85">Cast, save, and share</span> →{" "}
          <span className="text-white/85">Install page as app…</span>
        </p>
        <p className="text-[12px] text-white/40">
          The app still talks to the local orchestrator — keep <span className="font-mono">npm run dev</span> running. To remove it, open the app&apos;s
          ⋮ menu → Uninstall.
        </p>
      </div>
    </Section>
  );
}
