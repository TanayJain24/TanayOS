"use client";

import { RotateCw, WifiOff } from "lucide-react";
import { retryNow } from "@/lib/live";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";

/** Persistent strip while the orchestrator is unreachable. Nothing is faked meanwhile; see lib/live.ts. */
export function OfflineBanner() {
  const mode = useStore((s) => s.mode);
  const retryAt = useStore((s) => s.retryAt);
  const lastLiveAt = useStore((s) => s.lastLiveAt);
  const hasData = useStore((s) => s.projects.length > 0 || s.chat.length > 0);
  const now = useNow();

  if (mode !== "offline") return null;
  const secs = retryAt && now ? Math.max(0, Math.ceil((retryAt - now) / 1000)) : null;
  const since = lastLiveAt ? new Date(lastLiveAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : null;

  return (
    <div role="alert" className="border-b border-[#f87171]/25 bg-[#f87171]/[0.08] px-3 py-2 text-[12.5px] text-[#fecaca] sm:px-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <WifiOff className="size-3.5 shrink-0" />
        <span className="min-w-0 flex-1">
          <span className="font-medium">TanayOS backend is offline</span> — start it with{" "}
          <code className="rounded bg-black/30 px-1 font-mono text-[11.5px]">scripts/dev.sh</code> (or it will reconnect automatically).
          {hasData && since && <span className="text-[#fecaca]/60"> Showing stale data from {since}.</span>}
        </span>
        <span className="font-mono text-[11px] text-[#fecaca]/70" aria-live="off">
          {secs === null || secs === 0 ? "reconnecting…" : `retry in ${secs}s`}
        </span>
        <button
          type="button"
          onClick={retryNow}
          className={cn("inline-flex items-center gap-1 rounded-md border border-[#fecaca]/25 px-2 py-0.5 text-[11.5px] hover:bg-[#fecaca]/10")}
        >
          <RotateCw className="size-3" /> Retry now
        </button>
      </div>
    </div>
  );
}

/**
 * Greys out (and marks stale) the page while offline: it's the last real data, not live. A non-interactive scrim
 * instead of opacity/filter on <main>, which would trap fixed overlays (/launch, dialogs) inside it.
 */
export function StaleRegion({ children, className }: { children: React.ReactNode; className?: string }) {
  const offline = useStore((s) => s.mode === "offline");
  return (
    <main className={cn(className, "relative")} data-stale={offline ? "true" : undefined}>
      {children}
      {offline && (
        <div aria-hidden className="pointer-events-none absolute inset-0 z-20 bg-[#07080b]/40 backdrop-grayscale-[.7]" />
      )}
    </main>
  );
}
