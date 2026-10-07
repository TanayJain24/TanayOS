"use client";

import Link from "next/link";
import { useStore } from "@/lib/store";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export function ConnectionBadge() {
  const mode = useStore((s) => s.mode);
  const ws = useStore((s) => s.wsConnected);

  if (mode === "live" && ws) return null; // healthy: stay out of the way

  const { label, color, tip } =
    mode === "connecting"
      ? { label: "connecting", color: "#93c5fd", tip: "Reaching the orchestrator…" }
      : mode === "mock"
        ? { label: "offline · mock data", color: "#facc15", tip: "Orchestrator unreachable. Showing mock data; retrying every 15s." }
        : { label: "live · ws reconnecting", color: "#fb923c", tip: "REST is up but the WebSocket dropped. Reconnecting…" };

  return (
    <Tooltip>
      <TooltipTrigger
        render={<Link href="/settings" />}
        className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] tracking-wide uppercase"
        style={{ borderColor: `${color}40`, color, background: `${color}0d` }}
      >
        <span className="size-1.5 rounded-full" style={{ background: color }} />
        {label}
      </TooltipTrigger>
      <TooltipContent side="bottom">{tip}</TooltipContent>
    </Tooltip>
  );
}
